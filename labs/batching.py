"""Week 41: static vs continuous batching, simulated with a step-time model
step(b) = base + per_seq * b (a decode step for b sequences). Prefill is folded in base.
Check against the simple formula: one batch of B equal requests of L tokens takes L*step(B)."""

import heapq
import random


def step(b, base=0.020, per=0.002):
    return base + per * b


def simulate(kind, rate, n=2000, max_batch=16, seed=41, lmin=16, lmax=256):
    rng = random.Random(seed)
    at, arr = 0.0, []
    for _ in range(n):
        at += rng.expovariate(rate)
        arr.append((at, rng.randint(lmin, lmax)))
    t, i, running, waiting, done = 0.0, 0, [], [], []
    while len(done) < n:
        while i < n and arr[i][0] <= t:
            waiting.append(arr[i])
            i += 1
        if not running and not waiting:
            t = arr[i][0]
            continue
        if kind == "continuous" or not running:
            while waiting and len(running) < max_batch:
                a, length = waiting.pop(0)
                running.append([a, length, None])
        t += step(len(running))
        for r in running:
            r[1] -= 1
            if r[2] is None:
                r[2] = t  # first token
        for r in [r for r in running if r[1] <= 0]:
            running.remove(r)
            done.append((t - r[0], r[2] - r[0]))
    lat = sorted(x[0] for x in done)
    ttft = sorted(x[1] for x in done)
    return {"rate": rate, "throughput": round(n / t, 1),
            "p50_s": round(lat[n // 2], 3), "p99_s": round(lat[int(.99 * n)], 3),
            "ttft_p99_s": round(ttft[int(.99 * n)], 3)}


def formula_check(b=8, length=100):
    """No arrivals: a static batch of b requests of `length` tokens."""
    sim = length * step(b)
    t = 0.0
    for _ in range(length):
        t += step(b)
    return {"formula_s": round(sim, 6), "stepped_s": round(t, 6)}


_ = heapq
