"""Cache backend selection and the status reported to /health/ready."""

from __future__ import annotations

import time

from app.core.config import Settings
from app.infrastructure.cache_redis import RedisCacheBackend
from app.services import cache


def test_status_none_and_local():
    assert cache.cache_status(Settings(EXTRACT_CACHE_BACKEND="none")) == "none"
    assert cache.cache_status(Settings(EXTRACT_CACHE_BACKEND="local")) == "local"
    assert cache.cache_status(Settings(EXTRACT_CACHE_BACKEND="local", extract_cache_size=0)) == "none"


def test_redis_status_ok_without_recorded_failures(monkeypatch):
    monkeypatch.setattr(cache, "_redis_backend", None)
    settings = Settings(EXTRACT_CACHE_BACKEND="redis", REDIS_URL="redis://localhost:6379")
    assert cache.cache_status(settings) == "redis:ok"


def test_redis_status_degraded_during_cooldown(monkeypatch):
    backend = RedisCacheBackend(client=object())
    backend._cooldown_until = time.monotonic() + 100
    monkeypatch.setattr(cache, "_redis_backend", backend)
    settings = Settings(EXTRACT_CACHE_BACKEND="redis", REDIS_URL="redis://localhost:6379")
    assert cache.cache_status(settings) == "redis:degraded"


def test_get_backend_returns_same_redis_instance(monkeypatch):
    """Regression: the Redis backend must be a singleton (pool and cooldown survive requests)."""
    monkeypatch.setattr(cache, "_redis_backend", None)
    monkeypatch.setattr(cache, "_redis_backend_key", None)
    settings = Settings(EXTRACT_CACHE_BACKEND="redis", REDIS_URL="redis://localhost:6379")
    first = cache.get_backend(settings)
    second = cache.get_backend(settings)
    assert first is second
