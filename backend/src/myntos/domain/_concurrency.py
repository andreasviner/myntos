"""Shared async concurrency primitives for domain services."""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable


def make_loop_semaphore(
    concurrency: int,
) -> tuple[
    weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore],
    Callable[[], asyncio.Semaphore],
]:
    """Return ``(per_loop_map, getter)`` for a per-loop semaphore bounded to ``concurrency``."""
    per_loop: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
        weakref.WeakKeyDictionary()
    )

    def _get() -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        sem = per_loop.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(concurrency)
            per_loop[loop] = sem
        return sem

    return per_loop, _get
