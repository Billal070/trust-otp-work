"""Event-loop-safe per-panel async locks (serialize provider calls)."""

from __future__ import annotations

import asyncio
import weakref

_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def get_panel_lock(panel_id: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _LOCKS.setdefault(loop, {})
    lock = locks.get(panel_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[panel_id] = lock
    return lock
