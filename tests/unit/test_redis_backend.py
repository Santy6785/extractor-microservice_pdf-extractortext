"""Unit tests for Redis cache backend (fail-open, cooldown)."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import Settings
from app.dtos.extraction import ExtractResponse
from app.infrastructure.cache_redis import RedisCacheBackend


class _FailingRedis:
    """Redis client that raises on every call."""

    def get(self, key):
        raise ConnectionError("redis down")

    def set(self, key, value, ex=None):
        raise ConnectionError("redis down")


class _CountingRedis:
    """Redis client that counts calls and can be toggled to fail."""

    def __init__(self):
        self.get_calls = 0
        self.set_calls = 0
        self.fail = False

    def get(self, key):
        self.get_calls += 1
        if self.fail:
            raise ConnectionError("redis down")
        return None

    def set(self, key, value, ex=None):
        self.set_calls += 1
        if self.fail:
            raise ConnectionError("redis down")


def test_redis_get_returns_none_on_failure():
    backend = RedisCacheBackend(client=_FailingRedis())
    result = backend.get("any_key")
    assert result is None


def test_redis_put_does_not_raise_on_failure():
    backend = RedisCacheBackend(client=_FailingRedis())
    backend.put("any_key", ExtractResponse(content="x", page_count=1))  # should not raise


def test_redis_cooldown_prevents_retries():
    client = _CountingRedis()
    client.fail = True
    backend = RedisCacheBackend(client=client)
    settings = Settings(REDIS_FAILURE_COOLDOWN=60.0)
    backend._settings = settings

    # First call fails and triggers cooldown
    backend.get("k1")
    assert client.get_calls == 1

    # During cooldown, no connection attempt
    backend._cooldown_until = time.monotonic() + 100
    result = backend.get("k1")
    assert result is None
    assert client.get_calls == 1  # no additional call


def test_redis_cooldown_expires_and_retries():
    client = _CountingRedis()
    client.fail = True
    backend = RedisCacheBackend(client=client)
    settings = Settings(REDIS_FAILURE_COOLDOWN=0.0)
    backend._settings = settings

    # First call fails, cooldown = 0 so it expires immediately
    backend.get("k1")
    assert client.get_calls == 1

    # Cooldown expired (0 seconds), so it tries again
    backend.get("k1")
    assert client.get_calls == 2


def test_redis_get_success():
    client = _CountingRedis()
    client.fail = False
    # Simulate a stored value
    import json
    stored = ExtractResponse(content="cached", page_count=1).model_dump_json()
    original_get = client.get

    def get_with_value(key):
        client.get_calls += 1
        return stored.encode()

    client.get = get_with_value
    backend = RedisCacheBackend(client=client)
    result = backend.get("k1")
    assert result is not None
    assert result.content == "cached"


def test_redis_not_in_config_module():
    """Architecture guard: redis is only imported in cache_redis.py."""
    import pathlib

    cache_redis_source = pathlib.Path("app/infrastructure/cache_redis.py").read_text()
    assert "import redis" in cache_redis_source

    # No other app module should import redis
    for py_file in pathlib.Path("app").rglob("*.py"):
        if py_file.name == "cache_redis.py":
            continue
        source = py_file.read_text()
        assert "import redis" not in source, f"{py_file} should not import redis"
        assert "from redis" not in source, f"{py_file} should not import redis"


class _RecordingRedis:
    """Redis double that records SET arguments and stores values in memory."""

    def __init__(self):
        self.set_calls = []
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.set_calls.append((key, ex))
        self.data[key] = value.encode() if isinstance(value, str) else value


def test_put_accepts_float_ttl_and_sends_integer_ex():
    """Regression: extraction passes ttl=<float>; put must accept it and send an int EX."""
    client = _RecordingRedis()
    backend = RedisCacheBackend(client=client)
    backend.put("k", ExtractResponse(content="x", page_count=1), ttl=3600.0)
    assert client.set_calls == [("pdfx:cache:k", 3600)]
    assert isinstance(client.set_calls[0][1], int)


def test_store_without_ttl_omits_expiration():
    client = _RecordingRedis()
    backend = RedisCacheBackend(client=client)
    assert backend.store("k", ExtractResponse(content="x", page_count=1), ttl=None) == "ok"
    assert client.set_calls == [("pdfx:cache:k", None)]


def test_lookup_returns_miss_then_hit():
    backend = RedisCacheBackend(client=_RecordingRedis())
    assert backend.lookup("missing") == (None, "miss")
    backend.store("k", ExtractResponse(content="x", page_count=1), ttl=10)
    value, status = backend.lookup("k")
    assert status == "hit"
    assert value.content == "x"


def test_lookup_error_then_bypass_during_cooldown():
    client = _CountingRedis()
    client.fail = True
    backend = RedisCacheBackend(client=client)
    assert backend.lookup("k") == (None, "error")
    assert backend.lookup("k") == (None, "bypass")
    assert client.get_calls == 1


def test_store_error_then_bypass():
    backend = RedisCacheBackend(client=_FailingRedis())
    value = ExtractResponse(content="x", page_count=1)
    assert backend.store("k", value) == "error"
    assert backend.store("k", value) == "bypass"


def test_status_is_degraded_only_during_cooldown():
    client = _CountingRedis()
    client.fail = True
    backend = RedisCacheBackend(client=client)
    assert backend.status() == "redis:ok"
    backend.lookup("k")
    assert backend.status() == "redis:degraded"


def test_close_releases_redis_client():
    class _ClosableRedis:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    client = _ClosableRedis()
    backend = RedisCacheBackend(client=client)
    backend.close()

    assert client.closed is True
    assert backend._client is None


def test_redis_recovers_after_cooldown_expires(monkeypatch):
    """Redis is retried after cooldown and resumes serving cache operations."""

    class _RecoveringRedis(_RecordingRedis):
        fail = True

        def get(self, key):
            if self.fail:
                raise ConnectionError("redis down")
            return super().get(key)

        def set(self, key, value, ex=None):
            if self.fail:
                raise ConnectionError("redis down")
            return super().set(key, value, ex=ex)

    client = _RecoveringRedis()
    backend = RedisCacheBackend(
        settings=Settings(REDIS_FAILURE_COOLDOWN=5.0),
        client=client,
    )
    now = [100.0]
    monkeypatch.setattr(backend, "_now", lambda: now[0])

    value = ExtractResponse(content="recovered", page_count=1)

    # First Redis operation fails and starts the cooldown.
    assert backend.lookup("key") == (None, "error")
    assert backend.status() == "redis:degraded"

    # Calls during cooldown fail open without touching Redis.
    now[0] = 104.0
    assert backend.lookup("key") == (None, "bypass")
    assert client.set_calls == []

    # Once cooldown expires, the same client is retried and cache works again.
    client.fail = False
    now[0] = 106.0
    assert backend.store("key", value, ttl=30) == "ok"
    cached, status = backend.lookup("key")
    assert status == "hit"
    assert cached == value
    assert backend.status() == "redis:ok"
