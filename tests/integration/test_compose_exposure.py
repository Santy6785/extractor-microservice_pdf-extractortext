"""Integration tests that verify docker-compose and Dockerfile do not expose internal endpoints."""

from __future__ import annotations

import re
from pathlib import Path

import yaml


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


def _parse_duration_seconds(value) -> float:
    """Convierte una duración de Compose (ej. '40s', '1m', '90') a segundos."""
    if isinstance(value, bool):
        raise TypeError(f"Duración inválida: {value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(s|m|h)", text, re.IGNORECASE)
    if not match:
        raise ValueError(f"Duración de Compose no reconocida: {value!r}")
    amount, unit = match.groups()
    multiplier = {"s": 1, "m": 60, "h": 3600}[unit.lower()]
    return float(amount) * multiplier


def _service_stop_grace_periods(path: Path) -> dict[str, float]:
    """Devuelve {servicio: stop_grace_period en segundos} de un Compose."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    periods: dict[str, float] = {}
    for service_name, service in data.get("services", {}).items():
        period = service.get("stop_grace_period")
        if period is not None:
            periods[service_name] = _parse_duration_seconds(period)
    return periods


def _drain_timeout_default(command: list[str] | None) -> float | None:
    """Lee el valor por defecto de --timeout-graceful-shutdown '${VAR:-N}'."""
    if not command:
        return None
    for index, part in enumerate(command):
        if part == "--timeout-graceful-shutdown" and index + 1 < len(command):
            match = re.search(r":-(\d+(?:\.\d+)?)", command[index + 1])
            if match:
                return float(match.group(1))
    return None


def test_stop_grace_period_in_both_composes():
    """stop_grace_period debe ser mayor que el tiempo de drenaje (drain timeout).

    No se comprueba un valor fijo: lo que importa es la relación entre ambos
    tiempos, ya que el período de parada debe cubrir el drenaje plus margen.
    """
    for path in (_repo_root() / "docker-compose.yml", _repo_root() / "docker-compose.standalone.yml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        periods = _service_stop_grace_periods(path)
        assert periods, f"{path.name} no define stop_grace_period en ningún servicio"
        for service_name, period in periods.items():
            command = data.get("services", {}).get(service_name, {}).get("command")
            command = [str(p) for p in command] if isinstance(command, list) else None
            drain = _drain_timeout_default(command)
            if drain is not None:
                assert period > drain, (
                    f"En {path.name}, el servicio '{service_name}' tiene "
                    f"stop_grace_period={period}s menor o igual al drenaje={drain}s"
                )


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


def _uvicorn_commands(path: Path) -> list[list[str]]:
    """Devuelve las listas de comando de los servicios que arrancan uvicorn."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    commands: list[list[str]] = []
    for service in data.get("services", {}).values():
        command = service.get("command")
        if isinstance(command, list) and command and str(command[0]) == "uvicorn":
            commands.append([str(part) for part in command])
    return commands


def test_compose_applies_configured_uvicorn_graceful_timeout():
    """El comando uvicorn de cada Compose incluye el graceful shutdown con el drenaje configurado.

    Se interpreta el YAML en lugar de comparar texto, ya que una lista
    multilínea y una lista en una sola línea son equivalentes.
    """
    dockerfile = (_repo_root() / "Dockerfile").read_text()
    for path in (_repo_root() / "docker-compose.yml", _repo_root() / "docker-compose.standalone.yml"):
        commands = _uvicorn_commands(path)
        assert commands, f"{path.name} no define un comando uvicorn como lista"
        for command in commands:
            assert "app.main:app" in command, f"Falta app.main:app en {path.name}: {command}"
            assert "--timeout-graceful-shutdown" in command, (
                f"Falta --timeout-graceful-shutdown en {path.name}: {command}"
            )
            assert "${SHUTDOWN_DRAIN_TIMEOUT:-25}" in command, (
                f"Falta el valor por defecto del drenaje en {path.name}: {command}"
            )
    assert "--timeout-graceful-shutdown" in dockerfile
