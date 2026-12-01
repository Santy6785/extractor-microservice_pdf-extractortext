"""Process-level tests for the Consul entrypoint signal forwarding."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import time

import pytest


def _wait_for_file(path: Path, process: subprocess.Popen, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        if process.poll() is not None:
            raise AssertionError(f"entrypoint exited early with {process.returncode}")
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {path.name}")


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
@pytest.mark.parametrize("shutdown_signal", [signal.SIGTERM, signal.SIGINT])
def test_entrypoint_deregisters_and_forwards_shutdown_signal(tmp_path, shutdown_signal):
    root = Path(__file__).resolve().parents[1]
    entrypoint = root / "entrypoint-consul.sh"

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$*" >> "$CONSUL_CALL_LOG"\n'
        'case "$*" in\n'
        '  *"/v1/status/leader"*) exit 0 ;;\n'
        '  *"/v1/agent/service/register"*) exit 0 ;;\n'
        '  *"/v1/agent/service/deregister/"*) exit 0 ;;\n'
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    curl.chmod(0o755)

    call_log = tmp_path / "consul-calls.log"
    child_pid_file = tmp_path / "child.pid"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "CONSUL_CALL_LOG": str(call_log),
            "CHILD_PID_FILE": str(child_pid_file),
            "SERVICE_NAME": "extractor",
            "SERVICE_PORT": "80",
            "SERVICE_HEALTH_PATH": "/health",
            "SERVICE_ID": "extractor-shutdown-test",
            "CONSUL_HTTP_ADDR": "consul:8500",
            "CONSUL_HTTP_TOKEN": "",
        }
    )

    process = subprocess.Popen(
        [
            "/bin/sh",
            str(entrypoint),
            "sh",
            "-c",
            'echo $$ > "$CHILD_PID_FILE"; exec sleep 60',
        ],
        cwd=root,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_file(call_log, process)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if "service/register" in call_log.read_text(encoding="utf-8"):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("Consul registration was not attempted")

        _wait_for_file(child_pid_file, process)
        child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())

        process.send_signal(shutdown_signal)
        process.wait(timeout=8)

        calls = call_log.read_text(encoding="utf-8")
        assert "/v1/agent/service/deregister/extractor-shutdown-test" in calls

        # The entrypoint must forward SIGTERM to its child instead of orphaning it.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            pytest.fail("application child remained alive after entrypoint shutdown")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
