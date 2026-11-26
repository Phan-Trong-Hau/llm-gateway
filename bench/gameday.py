"""Ten scripted incidents on the real processes. The faults were chosen by the author of the code,
so this is a regression drill, NOT the week-26 exercise where another person picks them.

MTTD: injection -> first signal visible in /metrics or /ready (polled every 0.2 s).
MTTR: heal action -> first moment the next 20 requests are all 200 (for a single
provider: served again by that provider, so the breaker is closed before the next incident)."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time

import httpx

from bench.stack import METRICS, ROOT, stack

RATE = 30
OK = "ttft=20;n=8;itl=3"


def docker(*a):
    subprocess.run(["sudo", "-n", "docker", "compose", *a], check=True, cwd=ROOT,
                   capture_output=True)


class Drill:
    def __init__(self, s):
        self.s, self.rows, self.c = s, [], httpx.AsyncClient(timeout=10)

    async def one(self, tenant="t", stream=True, primary=False):
        t = time.monotonic()
        try:
            r = await self.c.post(
                f"http://127.0.0.1:{self.s.port}/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.s.keys[tenant]}",
                         "X-Request-Deadline-Ms": "4000"},
                json={"messages": [{"role": "user", "content": f"q{t}"}], "max_tokens": 32,
                      "stream": stream})
            ok = r.status_code == 200 and "[DONE]" in r.text
            code = r.status_code if r.status_code != 200 else (200 if ok else "cut")
            mixed = len({json.loads(x[6:]).get("model") for x in r.text.splitlines()
                         if x.startswith("data: {") and '"choices"' in x}) > 1
        except httpx.HTTPError as e:
            ok, code, mixed = False, type(e).__name__, False
        self.rows.append((t, tenant, code, time.monotonic() - t, mixed))
        return ok and (not primary or b'"model": "m0"' in r.content)

    async def load(self, stop, rate=RATE, tenant="t"):
        tasks = set()
        while not stop.is_set():
            k = asyncio.create_task(self.one(tenant))
            tasks.add(k)
            k.add_done_callback(tasks.discard)
            await asyncio.sleep(1 / rate)
        if tasks:
            await asyncio.wait(tasks)

    async def signals(self):
        try:
            r = await self.c.get(f"http://127.0.0.1:{self.s.port}/metrics", timeout=1,
                                 headers={"Authorization": f"Bearer {METRICS}"})
        except httpx.HTTPError:
            return {"down": 1}
        out = {"down": 0, "bad_attempts": 0, "5xx": 0, "degraded": 0, "shed": 0, "limited": 0,
               "recon": 0}
        for line in r.text.splitlines():
            k, _, v = line.rpartition(" ")
            if k.startswith("gateway_attempts_total") and 'outcome="ok"' not in k \
                    and "cancelled" not in k:
                out["bad_attempts"] += float(v)
            elif k.startswith("gateway_requests_total") and 'status="5' in k:
                out["5xx"] += float(v)
            elif k == 'gateway_state{what="redis_degraded"}':
                out["degraded"] = float(v)
            elif k == 'gateway_state{what="shed"}':
                out["shed"] = float(v)
        return out

    async def recon(self):
        return await asyncio.to_thread(lambda: sum(self.s.reconcile()["recon"].values()))

    async def incident(self, name, inject, heal, seconds=6, noisy=0, use_recon=False,
                       primary=False):
        self.rows = []
        stop = asyncio.Event()
        load = asyncio.create_task(self.load(stop))
        await asyncio.sleep(2)
        base = await self.signals()
        rb = await self.recon() if use_recon else 0
        t0 = time.monotonic()
        extra = asyncio.create_task(self.load(stop, noisy, "noisy")) if noisy else None
        await inject()
        mttd, why = None, None
        while time.monotonic() - t0 < seconds:
            if mttd is None:
                now = await self.signals()
                diff = [k for k, v in now.items() if v > base.get(k, 0)]
                if use_recon and not diff and await self.recon() > rb:
                    diff = ["reconciliation_queue"]
                if diff:
                    mttd, why = round(time.monotonic() - t0, 2), diff
            await asyncio.sleep(0.2)
        t1 = time.monotonic()
        stop.set()
        await load
        if extra:
            await extra
        during = [r for r in self.rows if t0 <= r[0] < t1 and r[1] == "t"]
        stop = asyncio.Event()
        t2 = time.monotonic()
        await heal()
        streak = 0
        while streak < 20 and time.monotonic() - t2 < 40:
            streak = streak + 1 if await self.one(primary=primary) else 0
            await asyncio.sleep(0.02)
        mttr = round(time.monotonic() - t2, 2) if streak >= 20 else None
        codes: dict = {}
        for r in during:
            codes[str(r[2])] = codes.get(str(r[2]), 0) + 1
        lat = sorted(r[3] for r in during if r[2] == 200)
        row = {"incident": name, "mttd_s": mttd, "signal": why, "mttr_s": mttr, "codes": codes,
               "success": round(codes.get("200", 0) / max(1, len(during)), 4),
               "p95_s": round(lat[int(.95 * len(lat))], 3) if lat else None,
               "mixed_model_answers": sum(r[4] for r in self.rows)}
        print(json.dumps(row), flush=True)
        return row


async def main():
    out = []
    with stack(fports=(9210, 9211), scenarios={0: OK, 1: OK},
               tenants={"t": {}, "noisy": {}},
               model_kw={"ttft_timeout": 1.0, "idle_timeout": 1.0},
               config={"max_attempts": 3, "scheduler": {"max_queue": 64, "per_tenant": 32},
                       "adaptive": {"initial": 16, "low": 8, "high": 24},
                       "degraded_share": 0.25}) as s:
        d = Drill(s)

        def sc(port, text):
            async def f():
                await asyncio.to_thread(s.scenario, port, text)
            return f

        async def both(text):
            await sc(9210, text)()
            await sc(9211, text)()
        heal0 = sc(9210, OK)
        for name, fault in (("1 provider returns 503", "status=503"),
                            ("2 provider hangs before headers", "hang=1"),
                            ("3 stream cut after 3 tokens", OK + ";cut=3"),
                            ("4 429 with Retry-After", "status=429;retry_after=5"),
                            ("5 200 with empty body", "empty=1"),
                            ("6 usage is absurd", OK + ";badusage=1")):
            out.append(await d.incident(name, sc(9210, fault), heal0, use_recon=name[0] == "6",
                                        primary=True))

        async def rstop():
            await asyncio.to_thread(docker, "kill", "redis")

        async def rstart():
            await asyncio.to_thread(docker, "up", "-d", "redis")
        out.append(await d.incident("7 Redis killed under load", rstop, rstart))

        async def kill():
            s.gw.send_signal(signal.SIGKILL)
            s.gw.wait()

        async def restart():
            await asyncio.to_thread(s.start_gateway)
        out.append(await d.incident("8 gateway SIGKILL", kill, restart, 3))
        out.append(await d.incident("9 all providers down", lambda: both("status=503"),
                                    lambda: both(OK)))

        async def nothing():
            pass
        out.append(await d.incident("10 noisy tenant, 10x", nothing, nothing, 6, noisy=300))
        await d.c.aclose()
        await asyncio.sleep(2)
        before = s.reconcile()
        # orphaned holds from the SIGKILL: sweep as the gateway would after their TTL
        from gateway.ledger import Ledger
        led = Ledger(s.db)
        swept = led.sweep(time.time() + 1000)
        led.db.close()
        after = s.reconcile()
    res = {"incidents": out, "reconcile_before_sweep": before, "swept": swept,
           "reconcile": after}
    print(json.dumps({k: res[k] for k in ("reconcile_before_sweep", "swept", "reconcile")}))
    with open("bench/results/gameday.json", "w") as f:
        json.dump(res, f, indent=1)


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(asyncio.run(main()))
