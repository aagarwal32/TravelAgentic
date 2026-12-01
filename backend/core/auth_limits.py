"""Sliding-window quotas for authentication attempts."""
from collections import OrderedDict, deque
from collections.abc import Callable
from math import ceil
from threading import Lock
from time import monotonic
from typing import Protocol

from core.config import settings

Key = tuple[str, str]


class RateLimiter(Protocol):
    def consume(self, key: Key, limit: int) -> int:
        """Record an allowed attempt and return zero, or return seconds until a retry."""
        ...


class MemoryRateLimiter:
    def __init__(self, window: int, clock: Callable[[], float] = monotonic):
        self.window = window
        self.clock = clock
        self.buckets: OrderedDict[Key, deque[float]] = OrderedDict()
        self.lock = Lock()

    def consume(self, key: Key, limit: int) -> int:
        with self.lock:
            now = self.clock()
            cutoff = now - self.window
            # Buckets are ordered by last accepted attempt. Reclaim inactive keys
            # even if they never attempt to sign in again.
            while self.buckets and next(iter(self.buckets.values()))[-1] <= cutoff:
                self.buckets.popitem(last=False)
            attempts = self.buckets.setdefault(key, deque())
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= limit:
                return max(1, ceil(attempts[0] + self.window - now))
            attempts.append(now)
            self.buckets.move_to_end(key)
            return 0


_auth_limiter = MemoryRateLimiter(settings.AUTH_RATE_WINDOW_SECONDS)


def get_auth_limiter() -> RateLimiter:
    return _auth_limiter
