"""Lifecycle state for the extractor service.

Pure Python module: no FastAPI or Starlette imports.
"""

from __future__ import annotations

import asyncio
import os
import signal
import threading


class LifecycleConflict(Exception):
    """Raised when a lifecycle transition is not allowed in the current mode."""


class Lifecycle:
    """Tracks service mode (running/paused/draining) and active extraction count."""

    def __init__(self) -> None:
        self.mode: str = "running"
        self.active: int = 0
        self._lock = threading.Lock()

    def is_accepting(self) -> bool:
        return self.mode == "running"

    def pause(self) -> None:
        with self._lock:
            if self.mode == "draining":
                raise LifecycleConflict("Cannot pause while draining")
            self.mode = "paused"

    def resume(self) -> None:
        with self._lock:
            if self.mode == "draining":
                raise LifecycleConflict("Cannot resume while draining")
            self.mode = "running"

    def start_draining(self) -> None:
        with self._lock:
            self.mode = "draining"

    def force_mode(self, mode: str) -> None:
        with self._lock:
            self.mode = mode

    def enter(self) -> None:
        with self._lock:
            self.active += 1

    def leave(self) -> None:
        with self._lock:
            self.active = max(0, self.active - 1)

    async def drain(self, timeout: float) -> int:
        deadline = asyncio.get_event_loop().time() + timeout
        while True:
            with self._lock:
                if self.active == 0:
                    return 0
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                with self._lock:
                    return self.active
            await asyncio.sleep(min(0.05, remaining))

    def reset(self) -> None:
        with self._lock:
            self.mode = "running"
            self.active = 0


lifecycle = Lifecycle()


def schedule_self_sigterm(delay: float = 0.5) -> None:
    asyncio.get_running_loop().call_later(delay, os.kill, os.getpid(), signal.SIGTERM)
