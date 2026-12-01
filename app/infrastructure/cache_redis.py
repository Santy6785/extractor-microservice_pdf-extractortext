"""Redis cache backend with fail-open resilience.

This is the only module in the repository that imports ``redis``.
Redis failures never propagate: ``lookup`` and ``store`` return a status
("bypass" during cooldown, "error" on exception) and extraction continues.
"""

from __future__ import annotations

import logging
import math
import threading
import time

import redis

from app.core.config import Settings
from app.dtos.extraction import ExtractResponse

logger = logging.getLogger(__name__)

_PREFIX = "pdfx:cache:"


def _ttl_seconds(ttl: float | None) -> int | None:
    """Redis EX requires a positive integer; None means no expiration."""
    if ttl is None or ttl <= 0:
        return None
    return max(1, math.ceil(ttl))


class RedisCacheBackend:
    """Redis-backed cache with fail-open and cooldown.

    - After a failure, ``REDIS_FAILURE_COOLDOWN`` seconds pass before the next
      connection attempt; during that window calls return ``"bypass"``.
    - The client (and its connection pool) is created once and reused.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        client: "redis.Redis | None" = None,
    ) -> None:
        self._settings = settings or Settings()
        self._client = client
        self._client_lock = threading.Lock()
        self._cooldown_until: float = 0.0
        self._prefix = _PREFIX

    def _now(self) -> float:
        return time.monotonic()

    def _in_cooldown(self) -> bool:
        return self._now() < self._cooldown_until

    def _mark_failure(self) -> None:
        self._cooldown_until = self._now() + self._settings.REDIS_FAILURE_COOLDOWN

    def _get_client(self) -> "redis.Redis":
        with self._client_lock:
            if self._client is None:
                if not self._settings.REDIS_URL:
                    raise RuntimeError("No Redis client configured and REDIS_URL is empty")
                self._client = redis.Redis.from_url(
                    url=self._settings.REDIS_URL,
                    socket_connect_timeout=self._settings.REDIS_CONNECT_TIMEOUT,
                    socket_timeout=self._settings.REDIS_TIMEOUT,
                    decode_responses=False,
                )
            return self._client

    def lookup(self, key: str) -> tuple[ExtractResponse | None, str]:
        """Return ``(value, status)``; status is hit, miss, bypass or error."""
        if self._in_cooldown():
            return None, "bypass"
        try:
            raw = self._get_client().get(self._prefix + key)
        except Exception as exc:
            logger.warning("Redis get failed for key %s: %s", key, exc)
            self._mark_failure()
            return None, "error"
        if raw is None:
            return None, "miss"
        try:
            return ExtractResponse.model_validate_json(raw), "hit"
        except Exception as exc:
            # Corrupt payload: treat as an error for this key, do not start a cooldown.
            logger.warning("Redis payload invalid for key %s: %s", key, exc)
            return None, "error"

    def store(self, key: str, value: ExtractResponse, ttl: float | None = None) -> str:
        """Store a value; return ``ok``, ``bypass`` or ``error``. Never raises."""
        if self._in_cooldown():
            return "bypass"
        try:
            self._get_client().set(
                self._prefix + key,
                value.model_dump_json(),
                ex=_ttl_seconds(ttl),
            )
        except Exception as exc:
            logger.warning("Redis put failed for key %s: %s", key, exc)
            self._mark_failure()
            return "error"
        return "ok"

    def status(self) -> str:
        """Known health for /health/ready: no network probe, only recorded state."""
        return "redis:degraded" if self._in_cooldown() else "redis:ok"

    def close(self) -> None:
        """Close the Redis client and its connection pool during application shutdown."""
        with self._client_lock:
            client = self._client
            self._client = None
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.warning("Failed to close Redis client cleanly", exc_info=True)

    # Convenience wrappers kept for callers that only need the value.
    def get(self, key: str) -> ExtractResponse | None:
        return self.lookup(key)[0]

    def put(self, key: str, value: ExtractResponse, ttl: float | None = None) -> None:
        self.store(key, value, ttl=ttl)
