"""In-memory sliding-window rate limiter for authentication endpoints."""

import math
import time
from collections import deque
from threading import Lock


class SlidingWindowRateLimiter:
    """Thread-safe per-key sliding-window attempt limiter."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check(self, key: str, limit: int, window_seconds: int) -> int:
        """Return 0 if allowed, otherwise seconds to wait before retrying."""
        if limit <= 0 or window_seconds <= 0:
            return 0
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return 0
            self._prune(bucket, cutoff)
            if not bucket:
                self._buckets.pop(key, None)
                return 0
            if len(bucket) >= limit:
                wait = (bucket[0] + window_seconds) - now
                return max(1, int(math.ceil(wait)))
            return 0

    def hit(self, key: str, window_seconds: int) -> None:
        """Record a single event timestamp for key."""
        if window_seconds <= 0:
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            self._prune(bucket, cutoff)
            bucket.append(now)

    def reset(self, key: str) -> None:
        """Clear recorded attempts for a single key (e.g. after successful sign-in)."""
        with self._lock:
            self._buckets.pop(key, None)

    def clear_all(self) -> None:
        """Clear all recorded buckets (useful in tests)."""
        with self._lock:
            self._buckets.clear()


auth_rate_limiter = SlidingWindowRateLimiter()
