"""Redis cache backend with fail-open resilience.

This is the only module in the repository that imports ``redis``.
All Redis failures are caught internally and treated as a cache bypass
(fail-open): the extraction proceeds without caching.
"""

from __future__ import annotations

import logging

import redis

from app.core.config import Settings
from app.dtos.extraction import ExtractResponse
from app.services.cache import CacheBackend

logger = logging.getLogger(__name__)


class RedisCacheBackend:
    """Redis-backed cache with fail-open and cooldown.

    - ``get``/``put`` never propagate exceptions; failures are logged as
      warnings and the caller proceeds as if the cache missed.
    - After a failure, ``REDIS_FAILURE_COOLDOWN`` seconds elapse before
      another connection attempt is made (result: ``"bypass"``).
    """

    def __init__(
        self,
        settings: Settings | None = None,
        client: "redis.Redis | None" = None,
    ) -> None:
        self._settings = settings or Settings()
        self._client = client
        self._cooldown_until: float = 0.0
        self._prefix = "pdfx:cache:"

    def _now(self) -> float:
        import time

        return time.monotonic()

    def _in_cooldown(self) -> bool:
        return self._now() < self._cooldown_until

    def _mark_failure(self) -> None:
        self._cooldown_until = self._now() + self._settings.REDIS_FAILURE_COOLDOWN

    def _get_client(self) -> "redis.Redis":
        if self._client is not None:
            return self._client
        if self._client is None and self._settings.REDIS_URL:
            return redis.Redis(
                url=self._settings.REDIS_URL,
                socket_connect_timeout=self._settings.REDIS_CONNECT_TIMEOUT,
                socket_timeout=self._settings.REDIS_TIMEOUT,
                decode_responses=False,
            )
        raise RuntimeError("No Redis client configured and REDIS_URL is empty")

    def get(self, key: str) -> ExtractResponse | None:
        """Retrieve a value from Redis. Returns None on any failure."""
        if self._in_cooldown():
            return None
        try:
            client = self._get_client()
            raw = client.get(self._prefix + key)
            if raw is None:
                return None
            return ExtractResponse.model_validate_json(raw)
        except Exception as exc:
            logger.warning("Redis get failed for key %s: %s", key, exc)
            self._mark_failure()
            return None

    def put(self, key: str, value: ExtractResponse) -> None:
        """Store a value in Redis with TTL. Silently ignores failures."""
        if self._in_cooldown():
            return
        try:
            client = self._get_client()
            payload = value.model_dump_json()
            client.set(
                self._prefix + key,
                payload,
                ex=self._settings.EXTRACT_CACHE_TTL,
            )
        except Exception as exc:
            logger.warning("Redis put failed for key %s: %s", key, exc)
            self._mark_failure()
