"""Adaptive concurrency (AIMD on time-to-first-token relative to each model's own baseline)."""

import time


class AdaptiveLimit:
    def __init__(self, initial=64, low=4, high=1024, tolerance=2.0, decrease=0.9,
                 window=30.0, hold=0.25, drift=1.1, clock=time.monotonic):
        self.value, self.low, self.high = float(initial), low, high
        self.tolerance, self.decrease, self.window, self.hold = tolerance, decrease, window, hold
        self.clock, self.last_cut, self.drift = clock, -1e9, drift
        self.base: dict[str, list] = {}  # model -> [window start, previous min, current min]

    def __call__(self) -> int:
        return int(self.value)

    def baseline(self, model: str) -> float | None:
        b = self.base.get(model)
        return min(b[1], b[2]) if b else None

    def observe(self, model: str, ttft: float, inflight: int, ok: bool = True) -> None:
        now = self.clock()
        b = self.base.setdefault(model, [now, float("inf"), float("inf")])
        if now - b[0] > self.window:
            # A model that became slower must not stay "faulty" forever, but taking the last
            # window as the new normal would learn the overload itself: rise at most 10%.
            b[0], b[1], b[2] = now, min(b[2], b[1] * self.drift), float("inf")
        if ok:
            b[2] = min(b[2], ttft)
            b[1] = min(b[1], ttft)
        base = min(b[1], b[2])
        if not ok or ttft > base * self.tolerance + 0.005:
            if now - self.last_cut >= self.hold:  # one cut per control interval
                self.value, self.last_cut = max(self.low, self.value * self.decrease), now
        elif inflight >= 0.7 * self.value:  # only grow when the limit is what binds
            self.value = min(self.high, self.value + 1 / self.value)
