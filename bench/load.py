"""Open-loop load generator: requests start on a Poisson schedule whatever the server does, and
latency is measured from the SCHEDULED start, so a stalled server cannot hide (no coordinated
omission). Generator lag is reported; a run whose lag p99 is large is not trustworthy."""

import argparse
import asyncio
import json
import random
import time

import uvloop


def pct(xs, *qs):
    xs = sorted(xs)
    return {f"p{q}": round(xs[min(len(xs) - 1, int(q / 100 * len(xs)))] * 1000, 2)
            for q in qs} if xs else {}


async def one(port, key, payload, sched, out, stats, timeout):
    loop = asyncio.get_running_loop()
    stats["lag"].append(loop.time() - sched)
    b = json.dumps(payload).encode()
    path = payload.pop("_path", "/v1/chat/completions")
    w = None
    try:
        async with asyncio.timeout(timeout):
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(f"POST {path} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {key}\r\nConnection:"
                    f" close\r\nContent-Type: application/json\r\nContent-Length: {len(b)}\r\n\r\n"
                    .encode() + b)
            head = await r.readuntil(b"\r\n\r\n")
            status = int(head[9:12])
            ttft, tail = None, b""
            while d := await r.read(65536):
                tail = (tail + d)[-400:] if ttft else tail + d
                if ttft is None and b'"content": "' in tail.replace(
                        b'"content": ""', b"").replace(b'"content":"', b'"content": "'):
                    ttft = loop.time() - sched
            ok = status == 200 and (b"[DONE]" in tail or not payload.get("stream"))
            out.append((sched, status if ok or status != 200 else 599, ttft,
                        loop.time() - sched))
    except (OSError, TimeoutError, asyncio.IncompleteReadError, ValueError) as e:
        out.append((sched, type(e).__name__, None, loop.time() - sched))
    finally:
        if w:
            w.close()


async def run(port, keys, rate, seconds, seed, stream=True, warm=2.0, timeout=30, words=20,
              max_tokens=64, cache=False, prefix="", nuniq=10**9, path=""):
    """keys: {name: (key, share)}. Returns summary per tenant plus raw rows."""
    rng, loop = random.Random(seed), asyncio.get_running_loop()
    names, shares = list(keys), [keys[k][1] for k in keys]
    outs, stats = {k: [] for k in keys}, {"lag": []}
    t0, at, tasks, i = loop.time() + 0.1, 0.0, set(), 0
    while at < seconds + warm:
        at += rng.expovariate(rate)
        d = t0 + at - loop.time()
        if d > 0:
            await asyncio.sleep(d)
        k = rng.choices(names, shares)[0]
        p = {"model": "auto", "messages": [{"role": "user", "content":
             f"{prefix}câu {rng.randrange(nuniq)} " + "xin chào " * words}],
             "max_tokens": max_tokens, "stream": stream}
        if cache:
            p["temperature"] = 0
        if path:
            p["_path"] = path
        t = asyncio.create_task(one(port, keys[k][0], p, t0 + at, outs[k], stats, timeout))
        tasks.add(t)
        t.add_done_callback(tasks.discard)
        i += 1
    while tasks:
        await asyncio.wait(set(tasks))
    res = {}
    for k, rows in outs.items():
        rows = [r for r in rows if r[0] >= t0 + warm]
        ok = [r for r in rows if r[1] == 200]
        codes: dict = {}
        for r in rows:
            codes[str(r[1])] = codes.get(str(r[1]), 0) + 1
        res[k] = {"offered": len(rows), "codes": codes, "goodput_rps": round(len(ok) / seconds, 1),
                  "ttft_ms": pct([r[2] for r in ok if r[2] is not None], 50, 95, 99),
                  "total_ms": pct([r[3] for r in ok], 50, 95, 99)}
    return {"rate": rate, "seconds": seconds, "seed": seed, "stream": stream,
            "generator_lag_ms": pct(stats["lag"], 50, 99), **res}


def go(*a, **k):
    return uvloop.run(run(*a, **k))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, required=True)
    a.add_argument("--key", required=True)
    a.add_argument("--rate", type=float, required=True)
    a.add_argument("--seconds", type=float, default=10)
    o = a.parse_args()
    print(json.dumps(go(o.port, {"t": (o.key, 1)}, o.rate, o.seconds, 1)), time.time())
