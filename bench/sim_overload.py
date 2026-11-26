"""Event-driven simulation (virtual time, fixed seed) of fairness and overload. The scheduler and
limiter classes are the real ones; only the clock and the server are simulated."""

import heapq
import json
import random
import sys

from gateway.overload import AdaptiveLimit
from gateway.scheduler import _Class


class W:
    def __init__(self, cost, at, tenant):
        self.cost, self.at, self.tenant = cost, at, tenant


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def noisy(seed=1, slots=4, service=0.1, seconds=60):
    """noisy offers 3x capacity, quiet offers 10% of it."""
    cap = slots / service

    def run(mode):
        rng, ev, n = random.Random(seed), [], 0
        for t, rate in (("noisy", 3 * cap), ("quiet", 0.1 * cap)):
            at = 0.0
            if mode == "alone" and t == "noisy":
                continue
            while at < seconds:
                at += rng.expovariate(rate)
                heapq.heappush(ev, (at, n, "arrive", t))
                n += 1
        fifo, drr, busy, waits = [], _Class(), 0, []
        while ev:
            now, _, kind, t = heapq.heappop(ev)
            if kind == "arrive":
                w = W(100, now, t)
                if mode == "fifo":
                    if len(fifo) < 512:
                        fifo.append(w)
                elif len(drr.queues.get(t, ())) < 128:
                    drr.add(t, 1.0, w)
            else:
                busy -= 1
            while busy < slots and (fifo or drr.size):
                w = fifo.pop(0) if fifo else drr.pop(100)
                busy += 1
                if w.tenant == "quiet":
                    waits.append(now - w.at)
                n += 1
                heapq.heappush(ev, (now + rng.expovariate(1 / service), n, "done", ""))
        return round(pct(waits, 0.95), 4)
    return {"seed": seed, "service": service, "fifo_quiet_p95": run("fifo"),
            "drr_quiet_p95": run("drr"), "alone_quiet_p95": run("alone")}


def goodput(seed=1, slots=20, service=0.1, timeout=1.0, seconds=60):
    """Goodput: requests finished within `timeout` of arrival, per second. A server slows down
    when more than `slots` calls run at once (context thrash factor)."""
    cap = slots / service

    def run(load, controlled):
        rng, ev, n = random.Random(seed), [], 0
        at = 0.0
        while at < seconds:
            at += rng.expovariate(load * cap)
            heapq.heappush(ev, (at, n, "arrive", 0.0))
            n += 1
        lim = AdaptiveLimit(initial=40, low=4, high=200, clock=lambda: now)
        queue, running, good, now, svc = [], 0, 0, 0.0, service
        while ev:
            now, _, kind, t0 = heapq.heappop(ev)
            if kind == "arrive":
                if controlled:
                    expect = (len(queue) + 1) * svc / max(1, lim())
                    if len(queue) < 200 and expect + svc < timeout:
                        queue.append(now)
                else:
                    queue.append(now)
            else:
                running -= 1
                start, arrived = t0
                svc = 0.9 * svc + 0.1 * (now - start)
                if controlled:
                    lim.observe("m", now - start, running + 1)
                good += now - arrived <= timeout
            while queue and running < (lim() if controlled else 400):
                arrived = queue.pop(0)
                if controlled and now - arrived > timeout - svc:
                    continue
                running += 1
                over = max(1.0, running / slots) ** 1.2
                n += 1
                heapq.heappush(ev, (now + rng.uniform(0.8, 1.2) * service * over, n, "done",
                                    (now, arrived)))
        return round(good / seconds, 1)
    return {"seed": seed, "capacity": cap,
            "controlled": {str(x): run(x, True) for x in (0.5, 1.0, 1.5, 2.0, 3.0)},
            "naive": {str(x): run(x, False) for x in (0.5, 1.0, 1.5, 2.0, 3.0)}}


if __name__ == "__main__":
    json.dump({"noisy": [noisy(s) for s in (1, 2, 3)], "goodput": [goodput(s) for s in (1, 2, 3)]},
              sys.stdout, indent=1)
