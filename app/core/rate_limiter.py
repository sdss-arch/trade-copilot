"""Async sliding-window rate limiter for external API compliance (e.g., IG Graph API 200 req/hr)."""

import asyncio
import time
from collections import deque


class SlidingWindowRateLimiter:
    """In-process async sliding-window rate limiter keyed by bucket name."""

    def __init__(self, max_calls: int, window_seconds: int = 3600) -> None:
        self.max_calls = max_calls
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, key: str = "default") -> bool:
        """Attempt to reserve a quota slot. Returns True if allowed, False if limit reached."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        async with self._lock:
            timestamps = self._buckets.setdefault(key, deque())
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if len(timestamps) >= self.max_calls:
                return False
            timestamps.append(now)
            return True

    async def remaining(self, key: str = "default") -> int:
        """Return remaining available calls in the current window."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        async with self._lock:
            timestamps = self._buckets.setdefault(key, deque())
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            return max(0, self.max_calls - len(timestamps))
