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
