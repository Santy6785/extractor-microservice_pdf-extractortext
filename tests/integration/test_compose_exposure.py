"""Integration tests that verify docker-compose and Dockerfile do not expose internal endpoints."""

from __future__ import annotations

from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_compose_traefik_routers_do_not_expose_internal():
    compose = (_repo_root() / "docker-compose.yml").read_text()
    standalone = (_repo_root() / "docker-compose.standalone.yml").read_text()

    for label_line in compose.splitlines() + standalone.splitlines():
        if "traefik.http.routers" in label_line:
            assert "/internal" not in label_line
            assert "/metrics" not in label_line
            assert "/trace" not in label_line
            assert "/health" not in label_line
            assert "/admin" not in label_line


def test_stop_grace_period_in_both_composes():
    compose = (_repo_root() / "docker-compose.yml").read_text()
    standalone = (_repo_root() / "docker-compose.standalone.yml").read_text()
    assert "stop_grace_period: 30s" in compose
    assert "stop_grace_period: 30s" in standalone


def test_health_live_in_both_composes():
    compose = (_repo_root() / "docker-compose.yml").read_text()
    standalone = (_repo_root() / "docker-compose.standalone.yml").read_text()
    assert "/health/live" in compose
    assert "/health/live" in standalone


def test_internal_token_in_both_composes():
    compose = (_repo_root() / "docker-compose.yml").read_text()
    standalone = (_repo_root() / "docker-compose.standalone.yml").read_text()
    assert "INTERNAL_TOKEN" in compose
    assert "INTERNAL_TOKEN" in standalone


def test_dockerfile_cmd_uses_uvicorn_not_uv_run():
    dockerfile = (_repo_root() / "Dockerfile").read_text()
    cmd_lines = [l for l in dockerfile.splitlines() if l.strip().startswith("CMD")]
    assert len(cmd_lines) >= 1
    cmd_line = cmd_lines[-1]
    assert "uvicorn" in cmd_line
    assert "uv run" not in cmd_line


def test_compose_applies_configured_uvicorn_graceful_timeout():
    compose = (_repo_root() / "docker-compose.yml").read_text()
    standalone = (_repo_root() / "docker-compose.standalone.yml").read_text()
    dockerfile = (_repo_root() / "Dockerfile").read_text()

    # Both Compose files override or define the command explicitly.
    for config in (compose, standalone):
        assert 'command: ["uvicorn", "app.main:app"' in config
        assert "--timeout-graceful-shutdown" in config
        assert "${SHUTDOWN_DRAIN_TIMEOUT:-25}" in config
    assert "--timeout-graceful-shutdown" in dockerfile
