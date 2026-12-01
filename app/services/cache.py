"""Thread-safe LRU cache and cache backends for PDF extraction results.

Keys are versioned sha256 digests of the PDF bytes (see ``make_cache_key``),
and values are ExtractResponse DTOs. Backends (local LRU, Redis, none) are
selected with EXTRACT_CACHE_BACKEND. Redis failures never reach callers:
the backend reports them as a status ("bypass" or "error") instead.

Does NOT import FastAPI or Starlette.
"""

from __future__ import annotations

import functools
import hashlib
import importlib.metadata
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol

from app.core.config import Settings
from app.dtos.extraction import ExtractResponse


class CacheBackend(Protocol):
    """Contract for cache backends.

    ``lookup`` returns ``(value, status)`` with status in
    ``hit | miss | bypass | error``. ``store`` returns ``ok | bypass | error``.
    ``status`` describes the backend's known health for /health/ready.
    """

    def lookup(self, key: str) -> tuple[ExtractResponse | None, str]: ...

    def store(
        self, key: str, value: ExtractResponse, ttl: float | None = None
    ) -> str: ...

    def status(self) -> str: ...


class LRUCache:
    """Thread-safe LRU cache with TTL, byte-limit eviction, and hit/miss stats.

    Stores ``(value, expires_at)`` tuples where ``expires_at`` is a
    ``time.monotonic()`` deadline (or ``None`` for no expiration).
    """

    def __init__(
        self,
        max_size: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._explicit_max_size = max_size
        self._cache: OrderedDict[str, tuple[ExtractResponse, float | None]] = (
            OrderedDict()
        )
        self._lock = threading.Lock()
        self._clock = clock
        self.hits: int = 0
        self.misses: int = 0
        self._current_bytes: int = 0

    @property
    def max_size(self) -> int:
        if self._explicit_max_size is not None:
            return self._explicit_max_size
        return Settings().extract_cache_size

    @max_size.setter
    def max_size(self, size: int | None) -> None:
        with self._lock:
            self._explicit_max_size = size
            if size is not None and size <= 0:
                self._cache.clear()
                self._current_bytes = 0
            elif size is not None:
                while len(self._cache) > size:
                    self._evict_one_locked()

    @property
    def max_bytes(self) -> int:
        return Settings().EXTRACT_CACHE_MAX_BYTES

    def _value_bytes(self, value: ExtractResponse) -> int:
        return len(value.content.encode("utf-8"))

    def _evict_one_locked(self) -> None:
        if not self._cache:
            return
        _, (value, _expires) = self._cache.popitem(last=False)
        self._current_bytes -= self._value_bytes(value)

    def _evict_for_bytes_locked(self, needed: int) -> None:
        while self._cache and self._current_bytes + needed > self.max_bytes:
            self._evict_one_locked()

    def _is_expired(self, expires_at: float | None, now: float) -> bool:
        return expires_at is not None and now >= expires_at

    def get(self, key: str) -> ExtractResponse | None:
        """Retrieve an item by key, updating its LRU position.

        Returns ``None`` if the entry is missing or expired (expired entries
        are removed).
        """
        now = self._clock()
        with self._lock:
            if self.max_size <= 0:
                self.misses += 1
                return None
            if key not in self._cache:
                self.misses += 1
                return None
            value, expires_at = self._cache[key]
            if self._is_expired(expires_at, now):
                del self._cache[key]
                self._current_bytes -= self._value_bytes(value)
                self.misses += 1
                return None
            self.hits += 1
            self._cache.move_to_end(key)
            return value

    def put(
        self,
        key: str,
        value: ExtractResponse,
        ttl: float | None = None,
    ) -> None:
        """Store an item by key with optional TTL.

        Evicts LRU entries to respect both entry count and byte limits.
        A value larger than the byte limit is not stored.
        """
        now = self._clock()
        expires_at: float | None = None
        if ttl is not None and ttl > 0:
            expires_at = now + ttl

        value_bytes = self._value_bytes(value)

        with self._lock:
            if self.max_size <= 0:
                return
            if value_bytes > self.max_bytes:
                return
            is_update = key in self._cache
            if is_update:
                old_value, _old_expires = self._cache[key]
                self._current_bytes -= self._value_bytes(old_value)
                self._cache.move_to_end(key)
            # A replacement does not increase the entry count.
            while not is_update and len(self._cache) >= self.max_size:
                self._evict_one_locked()
            # Then evict by byte limit
            self._evict_for_bytes_locked(value_bytes)
            self._cache[key] = (value, expires_at)
            self._current_bytes += value_bytes

    def clear(self) -> None:
        """Clear all entries from the cache."""
        with self._lock:
            self._cache.clear()
            self._current_bytes = 0

    def reset_stats(self) -> None:
        """Reset hit/miss counters to zero."""
        with self._lock:
            self.hits = 0
            self.misses = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)

    def __contains__(self, key: str) -> bool:
        with self._lock:
            return key in self._cache


class LocalCacheBackend:
    """Exposes the in-process LRU through the CacheBackend contract."""

    def __init__(self, cache: LRUCache) -> None:
        self._cache = cache

    def lookup(self, key: str) -> tuple[ExtractResponse | None, str]:
        value = self._cache.get(key)
        return value, ("hit" if value is not None else "miss")

    def store(self, key: str, value: ExtractResponse, ttl: float | None = None) -> str:
        self._cache.put(key, value, ttl=ttl)
        return "ok"

    def status(self) -> str:
        return "local"


class _InFlightEntry:
    """Tracks a single in-flight computation for a cache key."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: ExtractResponse | None = None
        self.exc: BaseException | None = None


class InFlight:
    """Single-flight coordination for cache key computation.

    The first caller for a key (the leader) runs ``fn``. Callers that arrive
    while it runs wait and receive the same result (``"coalesced"``) or the
    same exception. The entry is removed when the leader finishes, on success
    or failure, so a later call for that key runs ``fn`` again.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[str, _InFlightEntry] = {}

    def run(
        self,
        key: str,
        fn: Callable[[], ExtractResponse],
    ) -> tuple[ExtractResponse, str]:
        """Run ``fn`` for ``key`` unless it is already in flight.

        Returns ``(result, "miss")`` when this call ran ``fn``, or
        ``(result, "coalesced")`` when it waited for another call's result.
        """
        with self._lock:
            entry = self._inflight.get(key)
            is_leader = entry is None
            if entry is None:
                entry = _InFlightEntry()
                self._inflight[key] = entry

        if not is_leader:
            entry.event.wait()
            if entry.exc is not None:
                raise entry.exc
            assert entry.result is not None
            return entry.result, "coalesced"

        try:
            result = fn()
        except BaseException as exc:
            entry.exc = exc
            raise
        else:
            entry.result = result
            return result, "miss"
        finally:
            with self._lock:
                if self._inflight.get(key) is entry:
                    del self._inflight[key]
            entry.event.set()


# Default module-level cache instance using application settings
default_cache = LRUCache()

# Module-level single-flight coordinator shared by all backends.
inflight = InFlight()

_local_backend = LocalCacheBackend(default_cache)
_backend_lock = threading.Lock()
# Redis backend is a process-wide singleton: it keeps the connection pool and
# the cooldown state across requests.
_redis_backend: CacheBackend | None = None
_redis_backend_key: tuple | None = None


def get_backend(settings: Settings | None = None) -> CacheBackend | None:
    """Return the configured cache backend, or None if caching is disabled."""
    global _redis_backend, _redis_backend_key
    settings = settings or Settings()
    if settings.EXTRACT_CACHE_BACKEND == "none" or settings.extract_cache_size <= 0:
        return None
    if settings.EXTRACT_CACHE_BACKEND == "redis":
        key = (
            settings.REDIS_URL,
            settings.REDIS_CONNECT_TIMEOUT,
            settings.REDIS_TIMEOUT,
            settings.REDIS_FAILURE_COOLDOWN,
        )
        with _backend_lock:
            if _redis_backend is None or _redis_backend_key != key:
                # Lazy import: cache_redis imports this module.
                from app.infrastructure.cache_redis import RedisCacheBackend

                _redis_backend = RedisCacheBackend(settings=settings)
                _redis_backend_key = key
            return _redis_backend
    return _local_backend


def close() -> None:
    """Release the process-wide Redis backend, if it was initialized."""
    global _redis_backend, _redis_backend_key
    with _backend_lock:
        backend = _redis_backend
        _redis_backend = None
        _redis_backend_key = None
    close_backend = getattr(backend, "close", None)
    if callable(close_backend):
        close_backend()


def cache_status(settings: Settings) -> str:
    """Known state of the cache backend for /health/ready (no network probe)."""
    if settings.EXTRACT_CACHE_BACKEND == "none" or settings.extract_cache_size <= 0:
        return "none"
    if settings.EXTRACT_CACHE_BACKEND == "redis":
        with _backend_lock:
            backend = _redis_backend
        # No failures recorded yet (or backend not used yet) -> ok.
        return "redis:ok" if backend is None else backend.status()
    return "local"


def get(key: str) -> ExtractResponse | None:
    """Get value from default LRU cache by key."""
    return default_cache.get(key)


def put(key: str, value: ExtractResponse) -> None:
    """Put value into default LRU cache by key."""
    default_cache.put(key, value)


def clear() -> None:
    """Clear default LRU cache."""
    default_cache.clear()


@functools.lru_cache(maxsize=1)
def extractor_version() -> str:
    """Devuelve la versión del extractor basada en pymupdf."""
    try:
        version = importlib.metadata.version("pymupdf")
    except Exception:
        version = "unknown"
    return f"md1+pymupdf-{version}"


def make_cache_key(pdf_bytes: bytes, version: str) -> str:
    """Devuelve una clave de caché versionada.

    Combina la versión del extractor con el hash del contenido del PDF.
    """
    pdf_hash = hashlib.sha256(pdf_bytes).hexdigest()
    combined = f"{version}:{pdf_hash}"
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


__all__ = [
    "CacheBackend",
    "InFlight",
    "LRUCache",
    "LocalCacheBackend",
    "cache_status",
    "close",
    "clear",
    "default_cache",
    "extractor_version",
    "get",
    "get_backend",
    "inflight",
    "make_cache_key",
    "put",
]
