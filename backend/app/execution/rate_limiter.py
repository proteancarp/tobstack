"""In-process rolling-window rate limiter (one worker, one replica).

Window is the half-open interval (now - window_s, now]. Only admitted attempts
append a timestamp; limited attempts never enter or extend the window.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Admission:
    admitted: bool
    retry_after_s: int | None = None


class SlidingWindowLimiter:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        limit: int = 30,
        window_s: float = 60.0,
    ) -> None:
        self._clock = clock
        self._limit = limit
        self._window_s = window_s
        self._windows: dict[UUID, deque[float]] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}
        self._sweep_task: asyncio.Task | None = None

    def _lock_for(self, session_id: UUID) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = self._locks[session_id] = asyncio.Lock()
        return lock

    def _prune(self, dq: deque[float], now: float) -> None:
        while dq and dq[0] <= now - self._window_s:
            dq.popleft()

    async def admit(self, session_id: UUID) -> Admission:
        # Lock covers only the in-memory check-and-append, never database I/O.
        async with self._lock_for(session_id):
            now = self._clock()
            dq = self._windows.setdefault(session_id, deque())
            self._prune(dq, now)
            if len(dq) >= self._limit:
                retry = max(1, math.ceil(dq[0] + self._window_s - now))
                return Admission(False, retry)
            dq.append(now)
            return Admission(True, None)

    def sweep(self) -> int:
        """Evict sessions whose window is empty after pruning. Returns count evicted."""
        now = self._clock()
        evicted = 0
        for sid in list(self._windows):
            lock = self._locks.get(sid)
            if lock is not None and lock.locked():
                continue
            dq = self._windows[sid]
            self._prune(dq, now)
            if not dq:
                del self._windows[sid]
                self._locks.pop(sid, None)
                evicted += 1
        return evicted

    def start_sweeper(self, interval_s: float = 60.0) -> None:
        if self._sweep_task is not None and not self._sweep_task.done():
            return

        async def _run() -> None:
            while True:
                await asyncio.sleep(interval_s)
                self.sweep()

        self._sweep_task = asyncio.get_running_loop().create_task(_run())

    async def stop_sweeper(self) -> None:
        task, self._sweep_task = self._sweep_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
