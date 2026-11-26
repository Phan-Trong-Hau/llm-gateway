"""Single-process limiters, also the stricter fallback when Redis is down."""

import time
from collections import OrderedDict, deque


class TokenBucket:
    def __init__(self, rate: float, burst: float, clock=time.monotonic, max_keys: int = 50_000):
        self.rate, self.burst, self.clock, self.max_keys = rate, burst, clock, max_keys
        self.state: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def take(self, key: str, cost: float = 1, rate=None, burst=None) -> bool:
        rate = self.rate if rate is None else rate
        burst = self.burst if burst is None else burst
        now = self.clock()
        level, at = self.state.get(key, (burst, now))
        level = min(burst, level + max(0.0, now - at) * rate)
        ok = level >= cost
        self.state[key] = (level - cost if ok else level, now)
        self.state.move_to_end(key)
        if len(self.state) > self.max_keys:
            self.state.popitem(last=False)
        return ok


class SlidingWindow:
    """Exact log: at most `limit` events in any interval of `window` seconds."""

    def __init__(self, limit: int, window: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.log: dict[str, deque] = {}

    def take(self, key: str) -> bool:
        now, q = self.clock(), self.log.setdefault(key, deque())
        while q and q[0] <= now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


class TokenQuota:
    """Tokens per window: reserve input estimate + max output, settle to actual.

    An unsettled reservation counts in full until it leaves the window, so it cannot leak."""

    def __init__(self, window: float = 60, clock=time.monotonic):
        self.window, self.clock = window, clock
        self.items: dict[str, OrderedDict[str, tuple[float, int]]] = {}

    def _trim(self, key):
        q, cut = self.items.setdefault(key, OrderedDict()), self.clock() - self.window
        while q and next(iter(q.values()))[0] <= cut:
            q.popitem(last=False)
        return q

    def reserve(self, key: str, rid: str, tokens: int, limit: int) -> bool:
        q = self._trim(key)
        if sum(t for _, t in q.values()) + tokens > limit:
            return False
        q[rid] = (self.clock(), tokens)
        return True

    def settle(self, key: str, rid: str, actual: int) -> None:
        q = self._trim(key)
        if rid in q:
            if actual <= 0:
                del q[rid]
            else:
                q[rid] = (q[rid][0], actual)

    def used(self, key: str) -> int:
        return sum(t for _, t in self._trim(key).values())
