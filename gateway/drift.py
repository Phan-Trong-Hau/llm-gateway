"""Week 39: drift signals. Each returns (alarm, detail); thresholds are fixed here, not tuned on
the injected changes."""

import math


def psi(base: list[float], now: list[float], edges: list[float]) -> float:
    def hist(xs):
        c = [0] * (len(edges) + 1)
        for x in xs:
            c[sum(x >= e for e in edges)] += 1
        return [(v + 0.5) / (len(xs) + 0.5 * len(c)) for v in c]
    b, n = hist(base), hist(now)
    return sum((y - x) * math.log(y / x) for x, y in zip(b, n, strict=True))


def prompt_shift(base_lengths, now_lengths, limit=0.2):
    v = psi(base_lengths, now_lengths, [50, 100, 200, 400, 800, 1600])
    return v > limit, {"psi": round(v, 4)}


def canary(expected: dict[str, str], got: dict[str, str], max_changed=1):
    """Fixed prompts at temperature 0. More than max_changed changed answers: the model behind
    the name changed. One may flip from nondeterminism."""
    changed = [k for k in expected if got.get(k) != expected[k]]
    return len(changed) > max_changed, {"changed": len(changed), "of": len(expected)}


def price_change(book, model: str, t0: float, t1: float):
    a, b = book.at(model, t0), book.at(model, t1)
    return (a is None) != (b is None) or (a and b and (a.input, a.output) != (b.input, b.output)), \
        {"before": a and (a.input, a.output), "after": b and (b.input, b.output)}


def rate_shift(base_k, base_n, now_k, now_n, z=4.0):
    """Two-proportion z, used for refusal or error rate."""
    p = (base_k + now_k) / (base_n + now_n)
    se = math.sqrt(p * (1 - p) * (1 / base_n + 1 / now_n)) or 1e-9
    s = (now_k / now_n - base_k / base_n) / se
    return s > z, {"z": round(s, 2)}


def latency_shift(base, now, ratio=1.5):
    def med(x):
        return sorted(x)[len(x) // 2]
    r = med(now) / med(base)
    return r > ratio, {"median_ratio": round(r, 3)}
