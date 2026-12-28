"""Thread-safe bounded TTL cache and async single-flight deduplicator."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from threading import Lock
from typing import Awaitable, Callable, Generic, TypeVar

T = TypeVar("T")


class BoundedTTLCache(Generic[T]):
    """LRU-bounded in-memory TTL cache safe for concurrent FastAPI handlers."""

    def __init__(
        self,
        *,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._clock = clock
        self._lock = Lock()
        self._entries: OrderedDict[str, tuple[float, T]] = OrderedDict()

    def get(self, key: str) -> T | None:
        now = self._clock()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            expires_at, value = item
            if now >= expires_at:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return value

    def set(self, key: str, value: T, ttl_seconds: float) -> None:
        if ttl_seconds <= 0:
            return
        expires_at = self._clock() + ttl_seconds
        with self._lock:
            self._entries[key] = (expires_at, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


class SingleFlight:
    """Coalesce concurrent async calls sharing the same cache key."""

    def __init__(self) -> None:
        self._inflight: dict[str, asyncio.Task[object]] = {}
        self._lock = asyncio.Lock()

    async def do(self, key: str, factory: Callable[[], Awaitable[T]]) -> T:
        async with self._lock:
            existing = self._inflight.get(key)
            if existing is not None:
                task = existing
                is_owner = False
            else:
                task = asyncio.create_task(factory())
                self._inflight[key] = task
                is_owner = True

        try:
            return await asyncio.shield(task)  # type: ignore[return-value]
        finally:
            if is_owner:
                async with self._lock:
                    if self._inflight.get(key) is task:
                        self._inflight.pop(key, None)
