"""Thread-safe LRU cache for PDF extraction results.

Uses an OrderedDict protected by a threading.Lock.
Keys are sha256 hex digests of the PDF bytes, and values are ExtractResponse DTOs.
If extract_cache_size is 0, caching is disabled and nothing is stored.

Supports TTL (time-to-live), byte-limit eviction, and single-flight coordination
via the InFlight helper.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol, TypeVar

from app.core.config import Settings
from app.dtos.extraction import ExtractResponse

T = TypeVar("T")


class CacheBackend(Protocol):
    """Protocol for cache backends (local LRU or Redis)."""

    def get(self, key: str) -> ExtractResponse | None:
        """Retrieve a cached value by key."""
        ...

    def put(self, key: str, value: ExtractResponse) -> None:
        """Store a value by key."""
        ...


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
            if key in self._cache:
                old_value, _old_expires = self._cache[key]
                self._current_bytes -= self._value_bytes(old_value)
                self._cache.move_to_end(key)
            # Evict by entry count first
            while len(self._cache) >= self.max_size:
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


class _InFlightEntry:
    """Tracks a single in-flight computation for a cache key."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: ExtractResponse | None = None
        self.exc: BaseException | None = None
        self.ready = False


class InFlight:
    """Single-flight coordination for cache key computation.

    Guarantees that only one thread executes ``fn`` for a given key.
    Other threads waiting on the same key receive the same result
    (status ``"coalesced"``) or the same exception.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[str, _InFlightEntry] = {}

    def run(
        self,
        key: str,
        fn: Callable[[], ExtractResponse],
    ) -> tuple[ExtractResponse, str]:
        """Execute ``fn`` for ``key`` if not already in flight.

        Returns ``(result, "miss")`` if this thread executed ``fn``,
        or ``(result, "coalesced")`` if it waited for another thread's result.

        If ``fn`` raises, all waiters receive the same exception.
        The in-flight entry is always removed in ``finally``.
        """
        waiter_entry: _InFlightEntry | None = None
        with self._lock:
            entry = self._inflight.get(key)
            if entry is not None:
                waiter_entry = entry
            else:
                entry = _InFlightEntry()
                self._inflight[key] = entry

        if waiter_entry is not None:
            # Another thread is computing this key; wait for it outside the lock.
            waiter_entry.event.wait()
            if waiter_entry.exc is not None:
                raise waiter_entry.exc
            assert waiter_entry.result is not None
            return waiter_entry.result, "coalesced"

        # Execute outside the lock so other keys are not blocked.
        try:
            result = fn()
        except BaseException as exc:
            with self._lock:
                entry.exc = exc
                entry.result = None
                entry.event.set()  # notify waiters while holding the lock
            # Entry stays in _inflight with exc set; latecomers get the same error.
            raise exc

        with self._lock:
            entry.result = result
            entry.event.set()  # notify waiters while holding the lock
            self._inflight.pop(key, None)
        return result, "miss"


# Default module-level cache instance using application settings
default_cache = LRUCache()

# Module-level single-flight coordinator shared by all backends.
inflight = InFlight()


def get_backend() -> CacheBackend | None:
    """Return the configured cache backend, or None if caching is disabled."""
    settings = Settings()
    backend = settings.EXTRACT_CACHE_BACKEND
    if backend == "none" or settings.extract_cache_size <= 0:
        return None
    if backend == "local":
        return default_cache
    if backend == "redis":
        # Lazy import to avoid circular dependency (cache_redis imports cache).
        from app.infrastructure.cache_redis import RedisCacheBackend

        return RedisCacheBackend(settings=settings)
    return default_cache


def get(key: str) -> ExtractResponse | None:
    """Get value from default LRU cache by key."""
    return default_cache.get(key)


def put(key: str, value: ExtractResponse) -> None:
    """Put value into default LRU cache by key."""
    default_cache.put(key, value)


def clear() -> None:
    """Clear default LRU cache."""
    default_cache.clear()


__all__ = [
    "LRUCache",
    "default_cache",
    "inflight",
    "get_backend",
    "get",
    "put",
    "clear",
    "extractor_version",
    "make_cache_key",
    "InFlight",
    "CacheBackend",
]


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
