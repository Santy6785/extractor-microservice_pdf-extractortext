"""Fixtures globales para todos los tests del issue de auditoría."""

from __future__ import annotations

import asyncio

import pytest

from app.api.v1 import endpoints
from app.core.lifecycle import lifecycle
from app.core.metrics import metrics
from app.core.trace import trace_buffer
from app.services import cache


@pytest.fixture(autouse=True)
def _reset_state():
    """Resetea estado compartido antes de cada test."""
    lifecycle.reset()
    trace_buffer.clear()
    metrics.reset()
    cache.default_cache.clear()
    cache.default_cache.reset_stats()
    endpoints._esperando = 0
    yield
