"""Abort N client sockets at random moments against a real server; then look for leaks."""

import argparse
import asyncio
import gc
import json
import os
import random
import tempfile
import time

from fakeprovider.server import Fakes
from gateway.app import create_app
from gateway.providers import OpenAICompatible
from gateway.providers.base import make_client
from tests.helpers import M, body, new_ledger, raw_request, serve, services, until


def rss_mb():
    with open("/proc/self/statm") as f:
        return round(int(f.read().split()[1]) * 4096 / 1e6, 1)


async def hammer(ledger, n: int, conc: int, seed: int) -> dict:
    rng = random.Random(seed)
    async with serve(Fakes("n=20;ttft=20;itl=10")) as fp:
        cl = make_client(True)
        m = M("a", OpenAICompatible(f"http://127.0.0.1:{fp}/v1", "m", "", cl))
        sv = services(ledger, m)
        async with serve(create_app(sv.engine, services=sv)) as port:
            stages = {"before_response": 0, "mid_stream": 0, "complete": 0}

            async def one():
                r, w = await asyncio.open_connection("127.0.0.1", port)
                w.write(raw_request(body(stream=rng.random() < 0.7), port, "Connection: close\r\n"))
                got = b""
                try:
                    async with asyncio.timeout(rng.uniform(0, 0.3)):
                        while d := await r.read(4096):
                            got += d
                except TimeoutError:
                    pass
                stages["complete" if b"[DONE]" in got or b'"stop"' in got else
                       "mid_stream" if got else "before_response"] += 1
                w.transport.abort()

            async def worker(k):
                for _ in range(k):
                    await one()
            await worker(5)
            await until(lambda: not sv.tasks and sv.active == 0, 10)
            await asyncio.sleep(0.3)
            tasks, fds, rss0 = len(asyncio.all_tasks()), len(os.listdir("/proc/self/fd")), rss_mb()
            t = time.monotonic()
            await asyncio.gather(*(worker(n // conc) for _ in range(conc)))
            await until(lambda: not sv.tasks and sv.active == 0 and sv.engine.inflight == 0, 20)
            await asyncio.sleep(0.5)
            gc.collect()
            with ledger.tx() as db:
                holds = db.execute("SELECT count(*) FROM hold WHERE state='open'").fetchone()[0]
            out = {"n": n, "seconds": round(time.monotonic() - t, 1), **stages,
                   "tasks_before": tasks, "tasks_after": len(asyncio.all_tasks()),
                   "fds_before": fds, "fds_after": len(os.listdir("/proc/self/fd")),
                   "rss_mb_before": rss0, "rss_mb_after": rss_mb(), "open_holds": holds,
                   "active": sv.active, "slots": sv.scheduler.inflight,
                   "bulkhead": m.bulkhead.used, "reconcile": ledger.reconcile()}
        conns = cl._transport._pool.connections
        out["pool_connections"] = len(conns)
        out["orphans"] = sum(not c.is_idle() for c in conns)
        await cl.aclose()
    return out


if __name__ == "__main__":
    import pathlib
    a = argparse.ArgumentParser()
    a.add_argument("--n", type=int, default=10_000)
    a.add_argument("--conc", type=int, default=50)
    a.add_argument("--seed", type=int, default=1)
    o = a.parse_args()
    with tempfile.TemporaryDirectory() as d:
        led = new_ledger(pathlib.Path(d), 10**12)
        print(json.dumps(asyncio.run(hammer(led, o.n, o.conc, o.seed))))
        led.db.close()
