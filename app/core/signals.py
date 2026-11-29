"""Estado compartido para apagado ordenado del extractor.

Delegado a app.core.lifecycle. Los manejadores de SIGTERM/SIGINT los gestiona
uvicorn directamente; el drenaje ocurre en el lifespan de app/main.py.
"""

from __future__ import annotations

import logging

from app.core.lifecycle import lifecycle

logger = logging.getLogger(__name__)


def is_shutting_down() -> bool:
    """Retorna True si el servicio está en proceso de apagado."""
    return lifecycle.mode == "draining"


def set_shutting_down(state: bool) -> None:
    """Establece el flag de apagado."""
    if state:
        lifecycle.start_draining()
    else:
        lifecycle.force_mode("running")


def increment_active_extractions() -> None:
    """Incrementa el contador de extracciones en vuelo."""
    lifecycle.enter()


def decrement_active_extractions() -> None:
    """Decrementa el contador de extracciones en vuelo."""
    lifecycle.leave()


def get_active_extractions() -> int:
    """Retorna el número de extracciones en vuelo."""
    return lifecycle.active


def register_signal_handlers(
    loop, grace_period_seconds: float = 30.0
) -> None:
    """No registra nada; uvicorn maneja las señales nativamente."""
    logger.debug("SIGTERM/SIGINT los maneja uvicorn; el drenaje está en el lifespan")
