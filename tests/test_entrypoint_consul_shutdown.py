"""Process-level tests for the Consul entrypoint signal forwarding."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import time

import pytest


def _make_fake_curl(fake_bin: Path, call_log: Path) -> None:
    """Crea un fake curl que registra llamadas y responde OK a Consul.

    Simula -w '%{http_code}' imprimiendo 200 en stdout para los endpoints
    de registro y estado, ya que el entrypoint captura ese valor.
    """
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$*" >> "$CONSUL_CALL_LOG"\n'
        'case "$*" in\n'
        '  *"/v1/status/leader"*)\n'
        '    printf "200"\n'
        '    exit 0 ;;\n'
        '  *"/v1/agent/service/register"*)\n'
        '    printf "200"\n'
        '    exit 0 ;;\n'
        '  *"/v1/agent/service/deregister/"*)\n'
        '    exit 0 ;;\n'
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    curl.chmod(0o755)


def _make_failing_curl(fake_bin: Path) -> None:
    """Crea un fake curl que siempre falla (para verificar que no se llama)."""
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'echo "curl llamado inesperadamente" >&2\n'
        "exit 1\n",
        encoding="utf-8",
    )
    curl.chmod(0o755)


def _make_argument_recording_curl(fake_bin: Path, arg_log: Path) -> None:
    """Crea un fake curl que escribe cada argumento en una línea aparte.

    Esto permite verificar que el token de Consul llega como un único
    argumento y no se parte por word splitting.

    Simula -w '%{http_code}' imprimiendo 200 en stdout para los endpoints
    de registro y estado, ya que el entrypoint captura ese valor.
    """
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'for arg in "$@"; do\n'
        '  printf "%s\\n" "$arg" >> "$CONSUL_ARG_LOG"\n'
        "done\n"
        'case "$*" in\n'
        '  *"/v1/status/leader"*)\n'
        '    printf "200"\n'
        '    exit 0 ;;\n'
        '  *"/v1/agent/service/register"*)\n'
        '    printf "200"\n'
        '    exit 0 ;;\n'
        '  *"/v1/agent/service/deregister/"*)\n'
        '    exit 0 ;;\n'
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    curl.chmod(0o755)


def _run_entrypoint(
    tmp_path: Path,
    extra_env: dict[str, str],
    expect_register: bool = True,
) -> subprocess.Popen:
    """Lanza el entrypoint con un fake curl y devuelve el proceso."""
    root = Path(__file__).resolve().parents[1]
    entrypoint = root / "entrypoint-consul.sh"

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    if expect_register:
        _make_fake_curl(fake_bin, tmp_path / "consul-calls.log")
    else:
        _make_failing_curl(fake_bin)

    call_log = tmp_path / "consul-calls.log"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "CONSUL_CALL_LOG": str(call_log),
            "SERVICE_NAME": "extractor",
            "SERVICE_PORT": "80",
            "SERVICE_HEALTH_PATH": "/health",
            "SERVICE_ID": "extractor-tags-test",
            "CONSUL_HTTP_ADDR": "consul:8500",
            "CONSUL_HTTP_TOKEN": "",
        }
    )
    env.update(extra_env)

    return subprocess.Popen(
        [
            "/bin/sh",
            str(entrypoint),
            "sh",
            "-c",
            "exec sleep 60",
        ],
        cwd=root,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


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
        '  *"/v1/status/leader"*)\n'
        '    printf "200"\n'
        '    exit 0 ;;\n'
        '  *"/v1/agent/service/register"*)\n'
        '    printf "200"\n'
        '    exit 0 ;;\n'
        '  *"/v1/agent/service/deregister/"*)\n'
        '    exit 0 ;;\n'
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
        # Esperar hasta que child.pid contenga un PID numérico válido antes de
        # enviar la señal, evitando condiciones de carrera con SIGINT.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            content = child_pid_file.read_text(encoding="utf-8").strip()
            if content.isdigit():
                child_pid = int(content)
                break
            if process.poll() is not None:
                raise AssertionError(f"entrypoint exited early with {process.returncode}")
            time.sleep(0.02)
        else:
            raise AssertionError("child.pid never contained a valid PID")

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


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
@pytest.mark.parametrize(
    "tags_json,description",
    [
        ('{}', "objeto JSON"),
        ('"hola"', "string JSON"),
        ('42', "número JSON"),
        ('true', "booleano JSON"),
        ('[1, "hola"]', "array con número y string"),
        ('["hola", {}]', "array con string y objeto"),
        ('["hola", true]', "array con string y booleano"),
    ],
)
def test_tags_json_rejects_non_string_array(tmp_path, tags_json, description):
    """TRAEFIK_TAGS_JSON debe ser un array de strings; otros valores son rechazados."""
    process = _run_entrypoint(
        tmp_path,
        {"TRAEFIK_TAGS_JSON": tags_json},
        expect_register=False,
    )
    try:
        # El script debe salir rápidamente por falla de validación de tags,
        # sin intentar contactar a Consul.
        process.wait(timeout=5)
        assert process.returncode != 0, (
            f"TRAEFIK_TAGS_JSON={description} ({tags_json}) debió ser rechazado"
        )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
@pytest.mark.parametrize(
    "tags_json,description",
    [
        ('[]', "array vacío"),
        ('["traefik.enable=true"]', "array con un string"),
        ('["traefik.enable=true","traefik.http.routers.extractor.entrypoints=https"]', "array con múltiples strings"),
    ],
)
def test_tags_json_accepts_string_array(tmp_path, tags_json, description):
    """TRAEFIK_TAGS_JSON como array de strings es aceptado y se intenta el registro."""
    process = _run_entrypoint(
        tmp_path,
        {"TRAEFIK_TAGS_JSON": tags_json},
        expect_register=True,
    )
    try:
        call_log = tmp_path / "consul-calls.log"
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if call_log.exists() and "service/register" in call_log.read_text(encoding="utf-8"):
                break
            if process.poll() is not None:
                raise AssertionError(
                    f"entrypoint salió temprano con {process.returncode} para {description}"
                )
            time.sleep(0.02)
        else:
            raise AssertionError(f"Consul registration was not attempted para {description}")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


def _run_entrypoint_with_arg_log(
    tmp_path: Path,
    extra_env: dict[str, str],
) -> tuple[subprocess.Popen, Path]:
    """Lanza el entrypoint con un curl que registra cada argumento en una línea."""
    root = Path(__file__).resolve().parents[1]
    entrypoint = root / "entrypoint-consul.sh"

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    arg_log = tmp_path / "consul-args.log"
    _make_argument_recording_curl(fake_bin, arg_log)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "CONSUL_ARG_LOG": str(arg_log),
            "SERVICE_NAME": "extractor",
            "SERVICE_PORT": "80",
            "SERVICE_HEALTH_PATH": "/health",
            "SERVICE_ID": "extractor-token-test",
            "CONSUL_HTTP_ADDR": "consul:8500",
            "CONSUL_HTTP_TOKEN": "",
        }
    )
    env.update(extra_env)

    process = subprocess.Popen(
        [
            "/bin/sh",
            str(entrypoint),
            "sh",
            "-c",
            "exec sleep 60",
        ],
        cwd=root,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return process, arg_log


def _wait_for_register_in_arg_log(arg_log: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if arg_log.exists():
            content = arg_log.read_text(encoding="utf-8")
            if "/v1/agent/service/register" in content:
                return
        time.sleep(0.02)
    raise AssertionError("Consul registration was not attempted")


def _read_arg_log(arg_log: Path) -> list[str]:
    if not arg_log.exists():
        return []
    return arg_log.read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
def test_registration_with_token_sends_token_as_single_argument(tmp_path):
    """El token de Consul debe llegar como un único argumento -H X-Consul-Token."""
    token = "mi-token-con-espacios y caracteres especiales"
    process, arg_log = _run_entrypoint_with_arg_log(
        tmp_path,
        {"CONSUL_HTTP_TOKEN": token},
    )
    try:
        _wait_for_register_in_arg_log(arg_log)
        args = _read_arg_log(arg_log)
        token_args = [a for a in args if a.startswith("X-Consul-Token:")]
        assert any(a == f"X-Consul-Token:{token}" for a in token_args), (
            f"X-Consul-Token debe ser un único argumento con el token completo; "
            f"se obtuvo: {token_args}"
        )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
def test_registration_without_token_omits_token_header(tmp_path):
    """Sin CONSUL_HTTP_TOKEN no debe enviarse el encabezado X-Consul-Token."""
    process, arg_log = _run_entrypoint_with_arg_log(
        tmp_path,
        {"CONSUL_HTTP_TOKEN": ""},
    )
    try:
        _wait_for_register_in_arg_log(arg_log)
        args = _read_arg_log(arg_log)
        token_args = [a for a in args if a.startswith("X-Consul-Token:")]
        assert token_args == [], (
            f"No debía haber X-Consul-Token sin token definido: {token_args}"
        )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
def test_deregistration_with_token_sends_token_as_single_argument(tmp_path):
    """El desregistro con token debe enviar X-Consul-Token como un solo argumento."""
    token = "deregister-token-123"
    process, arg_log = _run_entrypoint_with_arg_log(
        tmp_path,
        {"CONSUL_HTTP_TOKEN": token},
    )
    try:
        _wait_for_register_in_arg_log(arg_log)
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=8)
        args = _read_arg_log(arg_log)
        # Debe haber una llamada a deregister con -H X-Consul-Token:<token>
        assert "-H" in args, f"Se esperaba -H en los argumentos: {args}"
        token_args = [a for a in args if a.startswith("X-Consul-Token:")]
        assert any(f"X-Consul-Token:{token}" == a for a in token_args), (
            f"El token debe llegar como argumento único: {token_args}"
        )
        assert any("http://consul:8500/v1/agent/service/deregister/extractor-token-test" == a for a in args), (
            f"Se esperaba llamada a deregister: {args}"
        )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


@pytest.mark.skipif(os.name != "posix" or not Path("/bin/sh").exists(), reason="requires a POSIX shell")
def test_deregistration_without_token_omits_token_header(tmp_path):
    """El desregistro sin token no debe enviar el encabezado X-Consul-Token."""
    process, arg_log = _run_entrypoint_with_arg_log(
        tmp_path,
        {"CONSUL_HTTP_TOKEN": ""},
    )
    try:
        _wait_for_register_in_arg_log(arg_log)
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=8)
        args = _read_arg_log(arg_log)
        token_args = [a for a in args if a.startswith("X-Consul-Token:")]
        assert token_args == [], (
            f"No debía haber X-Consul-Token sin token definido: {token_args}"
        )
        assert any("http://consul:8500/v1/agent/service/deregister/extractor-token-test" == a for a in args), (
            f"Se esperaba llamada a deregister: {args}"
        )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
