"""Soak: mixed traffic at a fixed open-loop rate, sampling RSS, FDs and tasks. Reports the REAL
duration; anything under 24 h is not the 24 h soak of the plan.
python -m bench.soak --minutes 30 [--workers 2]"""

import argparse
import asyncio
import json
import random
import time

from bench.load import one, pct
from bench.stack import stack
from tests.helpers import raw_request


async def abort(port, key, rng):
    try:
        _, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(raw_request({"messages": [{"role": "user", "content": "x"}], "stream": True},
                            port).replace(b"Bearer k", f"Bearer {key}".encode()))
        await asyncio.sleep(rng.uniform(0, 0.15))
        w.transport.abort()
    except OSError:
        pass


def slope_mb_per_h(samples):
    xs = [s["t"] / 3600 for s in samples]
    ys = [s["rss_mb"] for s in samples]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
                 / sum((x - mx) ** 2 for x in xs), 2)


async def main(o):
    rng, loop = random.Random(o.seed), asyncio.get_running_loop()
    samples, rows, stats, tasks, aborted = [], [], {"lag": []}, set(), 0
    with stack(scenarios={0: "ttft=30;n=10;itl=5;p_503=0.01;p_cut=0.005;seed=3", 1:
                          "ttft=30;n=10;itl=5"}, fports=(9210, 9211), workers=o.workers,
               tenants={"t": {"cache": True}}) as s:
        key, t0 = s.keys["t"], loop.time()
        at, nxt = 0.0, 0.0
        while at < o.minutes * 60:
            at += rng.expovariate(o.rate)
            d = t0 + at - loop.time()
            if d > 0:
                await asyncio.sleep(d)
            if rng.random() < 0.05:
                aborted += 1
                c = abort(9200, key, rng)
            else:
                p = {"model": "auto", "messages": [{"role": "user", "content":
                     f"câu {rng.randrange(5000)} " + "xin chào " * rng.randrange(5, 60)}],
                     "max_tokens": 64, "stream": rng.random() < 0.7}
                if rng.random() < 0.3:
                    p["temperature"] = 0
                c = one(9200, key, p, t0 + at, rows, stats, 20)
            t = asyncio.create_task(c)
            tasks.add(t)
            t.add_done_callback(tasks.discard)
            if at >= nxt:
                nxt = at + 15
                samples.append({"t": round(at), "rss_mb": s.rss_mb(), "fds": s.fds()})
        if tasks:
            await asyncio.wait(tasks)
        await asyncio.sleep(5)
        idle = {"rss_mb": s.rss_mb(), "fds": s.fds(), "reconcile": s.reconcile()}
    codes: dict = {}
    for r in rows:
        codes[str(r[1])] = codes.get(str(r[1]), 0) + 1
    half = samples[len(samples) // 2:]
    res = {"minutes": o.minutes, "is_24h": o.minutes >= 1440, "rate": o.rate, "seed": o.seed,
           "workers": o.workers, "requests": len(rows), "aborted": aborted, "codes": codes,
           "total_ms": pct([r[3] for r in rows if r[1] == 200], 50, 95, 99),
           "lag_ms": pct(stats["lag"], 50, 99), "idle_after": idle,
           "rss_slope_mb_per_h_second_half": slope_mb_per_h(half),
           "rss_first_quarter_mean": round(sum(x["rss_mb"] for x in samples[1:len(samples) // 4])
                                           / max(1, len(samples) // 4 - 1), 1),
           "rss_last_quarter_mean": round(sum(x["rss_mb"] for x in half[len(half) // 2:])
                                          / len(half[len(half) // 2:]), 1), "samples": samples}
    with open(f"bench/results/soak_{o.minutes}m.json", "w") as f:
        json.dump(res, f)
    print(json.dumps({k: v for k, v in res.items() if k != "samples"}))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--minutes", type=int, default=30)
    a.add_argument("--rate", type=float, default=50)
    a.add_argument("--workers", type=int, default=2)
    a.add_argument("--seed", type=int, default=1)
    t = time.time()
    asyncio.run(main(a.parse_args()))
