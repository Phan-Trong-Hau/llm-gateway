"""Week 44: replica choice in simulation: round robin, least outstanding work, prefix affinity,
and prefix affinity with a load bound (consistent hashing with bounded load). A request whose
prefix is cached on the chosen replica skips most of its prefill."""

import hashlib
import heapq
import random


def simulate(policy, replicas=4, rate=30.0, n=6000, prefixes=40, seed=44, bound=1.25,
             hot=0.5):
    rng = random.Random(seed)
    cache = [set() for _ in range(replicas)]
    busy = [0.0] * replicas  # time when each replica frees up (one queue per replica)
    load = [0] * replicas
    t, lat, rr, hits, per = 0.0, [], 0, 0, [0] * replicas
    ends: list = []
    for k in range(n):
        t += rng.expovariate(rate)
        while ends and ends[0][0] <= t:
            _, r = heapq.heappop(ends)
            load[r] -= 1
        pre = 0 if rng.random() < hot else rng.randrange(1, prefixes)  # one hot prefix
        h = int(hashlib.md5(str(pre).encode()).hexdigest(), 16)
        if policy == "round_robin":
            r = rr % replicas
            rr += 1
        elif policy == "least_work":
            r = min(range(replicas), key=lambda x: (busy[x], x))
        else:
            order = sorted(range(replicas), key=lambda x: hashlib.md5(
                f"{h}:{x}".encode()).hexdigest())  # rendezvous hashing
            r = order[0]
            if policy == "affinity_bounded":
                cap = bound * (sum(load) + 1) / replicas
                r = next((x for x in order if load[x] + 1 <= cap), order[0])
        hit = pre in cache[r]
        hits += hit
        cache[r].add(pre)
        service = 0.03 + (0.01 if hit else 0.09)  # decode + (cached or full) prefill
        start = max(t, busy[r])
        busy[r] = start + service
        load[r] += 1
        per[r] += 1
        heapq.heappush(ends, (busy[r], r))
        lat.append(busy[r] - t)
    lat.sort()
    return {"policy": policy, "p50_ms": round(lat[n // 2] * 1000, 1),
            "p99_ms": round(lat[int(.99 * n)] * 1000, 1), "prefix_hit": round(hits / n, 3),
            "max_share": round(max(per) / n, 3)}
