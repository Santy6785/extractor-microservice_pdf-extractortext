"""Distributed-trace context and in-memory trace buffer.

Pure Python module: no FastAPI or Starlette imports.
"""

from __future__ import annotations

import collections
import threading
from contextvars import ContextVar

from app.core.config import Settings

ALLOWED_TRACE_FIELDS = (
    "request_id",
    "method",
    "route",
    "status",
    "duration_ms",
    "cache",
    "error_kind",
)

trace_ctx: ContextVar[dict | None] = ContextVar(
    "trace_ctx", default=None
)


def set_trace_field(key: str, value: str) -> None:
    """Guarda un campo de traza en el contexto actual si existe y está permitido."""
    ctx = trace_ctx.get()
    if ctx is None:
        return
    if key in ("cache", "error_kind"):
        ctx[key] = value


def normalize_route(path: str) -> str:
    """Normaliza una ruta HTTP a una categoría de traza. Nunca devuelve el path crudo."""
    if path == "/extract":
        return "/extract"
    if path == "/api/v1/extract":
        return "/api/v1/extract"
    if path.startswith("/internal/"):
        return "internal"
    if path == "/health" or path.startswith("/health/"):
        return "health"
    return "other"


class TraceBuffer:
    """Buffer circular de registros de traza con capacidad limitada."""

    def __init__(self, capacity: int) -> None:
        self._buffer: collections.deque[dict] = collections.deque(maxlen=capacity)
        self._lock = threading.Lock()

    @property
    def capacity(self) -> int:
        return self._buffer.maxlen

    def add(self, record: dict) -> None:
        """Agrega un registro descartando claves fuera de ALLOWED_TRACE_FIELDS."""
        filtered = {k: v for k, v in record.items() if k in ALLOWED_TRACE_FIELDS}
        with self._lock:
            self._buffer.append(filtered)

    def list(self, limit: int) -> list[dict]:
        """Retorna los registros más recientes primero."""
        with self._lock:
            items = list(self._buffer)
        return items[-limit:][::-1]

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()


trace_buffer = TraceBuffer(Settings().TRACE_BUFFER_SIZE)
