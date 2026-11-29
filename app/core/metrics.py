"""Métricas internas del extractor.

Pure Python module: no FastAPI or Starlette imports.
"""

from __future__ import annotations

import threading


class Metrics:
    """Contadores e histogramas de latencia para extracciones."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.http_requests: dict[str, int] = {}
        self.errors: dict[str, int] = {}
        self.cache_counters: dict[str, int] = {
            "hit": 0,
            "miss": 0,
            "coalesced": 0,
            "bypass": 0,
            "error": 0,
            "disabled": 0,
        }
        self.extract_count: int = 0
        self.extract_sum_seconds: float = 0.0
        self.extract_max_seconds: float = 0.0
        self._buckets: list[float] = [0.1, 0.25, 0.5, 1, 2, 5, 10, 30]
        self.extract_buckets: dict[str, int] = {
            str(b): 0 for b in self._buckets
        }
        self.extract_buckets["+Inf"] = 0

    def inc_http(self, route: str, status: int) -> None:
        key = f"{route} {status}"
        with self._lock:
            self.http_requests[key] = self.http_requests.get(key, 0) + 1

    def inc_error(self, kind: str) -> None:
        with self._lock:
            self.errors[kind] = self.errors.get(kind, 0) + 1

    def inc_cache(self, result: str) -> None:
        with self._lock:
            self.cache_counters[result] = self.cache_counters.get(result, 0) + 1

    def observe_extract(self, seconds: float) -> None:
        with self._lock:
            self.extract_count += 1
            self.extract_sum_seconds += seconds
            if seconds > self.extract_max_seconds:
                self.extract_max_seconds = seconds
            placed = False
            for b in self._buckets:
                if seconds <= b:
                    self.extract_buckets[str(b)] += 1
                    placed = True
                    break
            if not placed:
                self.extract_buckets["+Inf"] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "http_requests": dict(self.http_requests),
                "errors": dict(self.errors),
                "cache": dict(self.cache_counters),
                "extract_latency": {
                    "count": self.extract_count,
                    "sum_seconds": self.extract_sum_seconds,
                    "max_seconds": self.extract_max_seconds,
                    "buckets": dict(self.extract_buckets),
                },
            }

    def reset(self) -> None:
        with self._lock:
            self.http_requests.clear()
            self.errors.clear()
            for k in self.cache_counters:
                self.cache_counters[k] = 0
            self.extract_count = 0
            self.extract_sum_seconds = 0.0
            self.extract_max_seconds = 0.0
            for k in self.extract_buckets:
                self.extract_buckets[k] = 0


metrics = Metrics()
