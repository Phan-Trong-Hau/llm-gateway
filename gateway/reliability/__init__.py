import asyncio
import random
import time
from collections import deque

from gateway.limits.local import TokenBucket

__all__ = ["Breaker", "Bulkhead", "RetryBudget", "TokenBucket", "backoff"]


class Breaker:
    """One per provider x model. Three consecutive successful probes close it."""

    def __init__(self, window=30.0, min_calls=20, ratio=0.5, cooldown=10.0, clock=time.monotonic,
                 probes=1, streak=10):
        self.window, self.min, self.ratio, self.cooldown = window, min_calls, ratio, cooldown
        self.clock, self.events, self.opened, self.probing = clock, deque(), None, False
        self.probes, self.passed = probes, 0
        self.streak, self.row = streak, 0  # a warm window must not delay a clear outage

    @property
    def state(self) -> str:
        if self.opened is None:
            return "closed"
        return "half_open" if self.clock() - self.opened >= self.cooldown else "open"

    def allow(self) -> bool:
        if self.opened is None:
            return True
        if self.clock() - self.opened < self.cooldown or self.probing:
            return False
        self.probing = True
        return True

    def release(self) -> None:
        """Call ended without saying anything about provider health (e.g. client cancelled)."""
        self.probing = False

    def record(self, ok: bool) -> None:
        now = self.clock()
        if self.opened is not None:
            if not self.probing:
                return  # late result from before the breaker opened
            self.probing = False
            self.passed = self.passed + 1 if ok else 0
            if not ok:
                self.opened = now
            elif self.passed >= self.probes:
                self.opened, self.passed = None, 0
                self.events.clear()
            return
        self.row = 0 if ok else self.row + 1
        self.events.append((now, ok))
        while self.events and now - self.events[0][0] > self.window:
            self.events.popleft()
        bad = sum(not e[1] for e in self.events)
        if len(self.events) >= self.min and (bad / len(self.events) >= self.ratio
                                             or self.row >= self.streak):
            self.opened, self.row = now, 0


class RetryBudget:
    """Process-wide ceiling: extra attempts <= burst + ratio x requests. The gateway is the
    only layer that retries; adapters never do."""

    def __init__(self, ratio: float = 0.2, burst: float = 20):
        self.ratio, self.burst, self.level = ratio, burst, burst

    def request(self) -> None:
        self.level = min(self.burst, self.level + self.ratio)

    def take(self) -> bool:
        if self.level < 1:
            return False
        self.level -= 1
        return True


def backoff(attempt: int, rng: random.Random, base: float = 0.1, cap: float = 2.0) -> float:
    """Full jitter."""
    return rng.uniform(0, min(cap, base * 2 ** attempt))


class Bulkhead:
    """Caps in-flight calls per model so one slow provider cannot hold every slot."""

    def __init__(self, limit: int = 256):
        self.limit, self.used = limit, 0

    def try_enter(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True

    def leave(self) -> None:
        self.used -= 1


async def sleep_within(seconds: float, deadline: float) -> bool:
    if time.monotonic() + seconds >= deadline:
        return False
    await asyncio.sleep(seconds)
    return True
