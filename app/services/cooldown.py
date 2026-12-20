"""Per-user number-allocation cooldown (monotonic, concurrency-safe)."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable


class CooldownGuard:
    """Held while allocating: prevents rapid double-taps from bypassing."""

    def __init__(
        self,
        owner: "NumberAllocationCooldown",
        user_id: int,
        seconds: int,
        lock: asyncio.Lock,
    ) -> None:
        self._owner = owner
        self._user_id = user_id
        self._seconds = seconds
        self._lock = lock
        self.remaining = 0

    async def __aenter__(self) -> "CooldownGuard":
        await self._lock.acquire()
        if self._seconds <= 0:
            self.remaining = 0
            return self
        last = self._owner._last.get(self._user_id)
        if last is not None:
            remaining = (last + self._seconds) - self._owner._clock()
            if remaining > 0:
                self.remaining = max(1, math.ceil(remaining))
        return self

    def mark(self) -> None:
        """Start the cooldown after a number was actually allocated."""
        if self._seconds > 0:
            self._owner._last[self._user_id] = self._owner._clock()

    async def __aexit__(self, *exc_info) -> None:
        self._lock.release()


class NumberAllocationCooldown:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last: dict[int, float] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock_for(self, user_id: int) -> asyncio.Lock:
        lock = self._locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[user_id] = lock
        return lock

    def guard(self, user_id: int, seconds: int) -> CooldownGuard:
        return CooldownGuard(
            self, user_id, max(0, int(seconds)), self._lock_for(user_id)
        )

    def reset(self, user_id: int | None = None) -> None:
        if user_id is None:
            self._last.clear()
        else:
            self._last.pop(user_id, None)


allocation_cooldown = NumberAllocationCooldown()
