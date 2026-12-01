"""Unit tests for cache backend: TTL, byte limit, InFlight, versioned keys."""

from __future__ import annotations

import threading
import time
from unittest.mock import patch

import pytest

from app.core.config import Settings
from app.dtos.extraction import ExtractResponse
from app.services.cache import (
    CacheBackend,
    InFlight,
    LRUCache,
    extractor_version,
    get_backend,
    inflight,
    make_cache_key,
)
from app.services import cache as cache_module


def test_extractor_version_format():
    v = extractor_version()
    assert v.startswith("md1+pymupdf-")


def test_make_cache_key_deterministic():
    v = "test-version"
    k1 = make_cache_key(b"hello", v)
    k2 = make_cache_key(b"hello", v)
    assert k1 == k2
    assert len(k1) == 64


def test_make_cache_key_changes_with_bytes():
    v = "test-version"
    assert make_cache_key(b"a", v) != make_cache_key(b"b", v)


def test_make_cache_key_changes_with_version():
    assert make_cache_key(b"hello", "v1") != make_cache_key(b"hello", "v2")


# --- TTL with fake clock ---

def test_ttl_expires_with_fake_clock():
    now = [1000.0]
    c = LRUCache(max_size=10, clock=lambda: now[0])
    r = ExtractResponse(content="temp", page_count=1)
    c.put("k1", r, ttl=10.0)
    assert c.get("k1") == r
    now[0] = 1011.0
    assert c.get("k1") is None


def test_ttl_zero_means_no_expiration():
    now = [1000.0]
    c = LRUCache(max_size=10, clock=lambda: now[0])
    r = ExtractResponse(content="temp", page_count=1)
    c.put("k1", r, ttl=0)
    now[0] = 999999.0
    assert c.get("k1") == r


# --- Byte limit ---

def test_value_larger_than_max_bytes_not_stored():
    with patch("app.services.cache.Settings") as mock_settings:
        mock_settings.return_value.EXTRACT_CACHE_MAX_BYTES = 50
        c2 = LRUCache(max_size=10)
        big = ExtractResponse(content="x" * 200, page_count=1)
        c2.put("big", big)
        assert c2.get("big") is None
        assert len(c2) == 0


def test_byte_limit_evicts_when_needed():
    with patch("app.services.cache.Settings") as mock_settings:
        mock_settings.return_value.EXTRACT_CACHE_MAX_BYTES = 10
        c = LRUCache(max_size=10)
        r1 = ExtractResponse(content="aaaa", page_count=1)  # 4 bytes
        r2 = ExtractResponse(content="bbbbbbbbbb", page_count=1)  # 10 bytes
        c.put("k1", r1)
        c.put("k2", r2)  # 14 > 10, evict k1 first
        assert c.get("k1") is None
        assert c.get("k2") == r2


# --- InFlight single-flight ---

def test_inflight_single_execution():
    infl = InFlight()
    counter = [0]
    lock = threading.Lock()

    def compute():
        with lock:
            counter[0] += 1
        time.sleep(0.05)
        return ExtractResponse(content="computed", page_count=1)

    results = []
    barrier = threading.Barrier(5)

    def worker():
        barrier.wait()
        res, status = infl.run("key1", compute)
        results.append((res, status))

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert counter[0] == 1, f"fn executed {counter[0]} times"
    statuses = [s for _, s in results]
    assert statuses.count("miss") == 1
    assert statuses.count("coalesced") == 4
    # All results should be the same object
    assert all(r is results[0][0] for r, _ in results)


def test_inflight_exception_propagated_to_all():
    """Waiters get the leader's exception; the entry is cleared afterwards."""
    infl = InFlight()
    call_count = [0]
    barrier = threading.Barrier(3)

    def failing_compute():
        call_count[0] += 1
        time.sleep(0.2)  # keep the flight open so the other callers coalesce
        raise ValueError("compute failed")

    errors = []

    def worker():
        barrier.wait()
        try:
            infl.run("key1", failing_compute)
        except ValueError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for t_ in threads:
        t_.start()
    for t_ in threads:
        t_.join()

    assert call_count[0] == 1, f"fn executed {call_count[0]} times"
    assert len(errors) == 3
    assert all(e == "compute failed" for e in errors)
    assert infl._inflight == {}, "in-flight entry must be removed after failure"


def test_inflight_retries_after_failure():
    """A failure is not cached: the next call for the same key runs fn again."""
    infl = InFlight()
    calls = [0]

    def flaky():
        calls[0] += 1
        if calls[0] == 1:
            raise ValueError("transient")
        return ExtractResponse(content="ok", page_count=1)

    with pytest.raises(ValueError):
        infl.run("key1", flaky)
    result, status = infl.run("key1", flaky)
    assert status == "miss"
    assert result.content == "ok"
    assert calls[0] == 2
    assert infl._inflight == {}


# --- Config validation ---

def test_config_redis_without_url_fails():
    try:
        Settings(EXTRACT_CACHE_BACKEND="redis", REDIS_URL="")
        assert False, "Should have raised ValidationError"
    except Exception:
        pass


def test_config_redis_with_url_ok():
    s = Settings(EXTRACT_CACHE_BACKEND="redis", REDIS_URL="redis://localhost:6379")
    assert s.EXTRACT_CACHE_BACKEND == "redis"
    assert s.REDIS_URL == "redis://localhost:6379"


def test_get_backend_none_when_max_size_zero():
    with patch("app.services.cache.Settings") as mock_settings:
        mock_settings.return_value.EXTRACT_CACHE_BACKEND = "local"
        mock_settings.return_value.extract_cache_size = 0
        assert get_backend() is None


# --- Architecture guard: cache module has no FastAPI/Starlette ---

def test_cache_module_no_fastapi_import():
    import pathlib

    source = pathlib.Path("app/services/cache.py").read_text()
    assert "from fastapi" not in source
    assert "from starlette" not in source
    assert "import fastapi" not in source
    assert "import starlette" not in source


def test_cache_protocol_is_protocol():
    assert isinstance(CacheBackend, type) or hasattr(CacheBackend, "_is_protocol")


def test_close_releases_and_resets_process_redis_backend(monkeypatch):
    class _ClosableBackend:
        closed = False

        def close(self):
            self.closed = True

    backend = _ClosableBackend()
    monkeypatch.setattr(cache_module, "_redis_backend", backend)
    monkeypatch.setattr(cache_module, "_redis_backend_key", ("redis://example",))

    cache_module.close()

    assert backend.closed is True
    assert cache_module._redis_backend is None
    assert cache_module._redis_backend_key is None


def test_lru_replacing_existing_key_does_not_evict_another_entry():
    """Replacing a key updates its value and recency without reducing capacity."""
    c = LRUCache(max_size=2)
    original = ExtractResponse(content="original", page_count=1)
    replacement = ExtractResponse(content="replacement", page_count=1)
    other = ExtractResponse(content="other", page_count=1)

    c.put("k1", original)
    c.put("k2", other)
    c.put("k1", replacement)

    assert len(c) == 2
    assert c.get("k1") == replacement
    assert c.get("k2") == other
