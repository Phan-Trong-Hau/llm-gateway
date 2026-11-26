"""Week 50 (local only, no cloud): 2 replicas on one host sharing the ledger, a rolling restart
under traffic, then disaster recovery from an online SQLite backup. Times are measured."""

import asyncio
import json
import signal
import sqlite3
import time
from pathlib import Path

import httpx

from bench.stack import stack
from gateway.ledger import Ledger


async def traffic(ports, key, stop, out):
    async with httpx.AsyncClient(timeout=10) as c:
        i = 0
        while not stop.is_set():
            port = ports[i % 2]
            i += 1
            try:
                r = await c.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                                 headers={"Authorization": f"Bearer {key}"},
                                 json={"messages": [{"role": "user", "content": f"q{i}"}],
                                       "stream": True})
                ok = r.status_code == 200 and "[DONE]" in r.text
            except httpx.HTTPError:
                ok = False
            if not ok:  # a client with two addresses retries on the other one
                try:
                    r = await c.post(f"http://127.0.0.1:{ports[i % 2]}/v1/chat/completions",
                                     headers={"Authorization": f"Bearer {key}"},
                                     json={"messages": [{"role": "user", "content": f"r{i}"}],
                                           "stream": True})
                    out["retried_ok"] += r.status_code == 200 and "[DONE]" in r.text
                except httpx.HTTPError:
                    pass
            out["ok" if ok else "failed_first_try"] += 1
            await asyncio.sleep(0.02)


async def main():
    res = {}
    with stack(scenarios={0: "ttft=20;n=20;itl=20"}) as s:
        a = s.gw
        s.port = 9201
        b = s.start_gateway()
        s.port = 9200
        out = {"ok": 0, "failed_first_try": 0, "retried_ok": 0}
        stop = asyncio.Event()
        t = asyncio.create_task(traffic((9200, 9201), s.keys["t"], stop, out))
        await asyncio.sleep(2)
        t0 = time.monotonic()
        a.send_signal(signal.SIGTERM)  # rolling: A drains, then comes back
        a.wait(30)
        drained = time.monotonic() - t0
        s.gw = None
        s.start_gateway()
        res["restart_a_seconds"] = round(time.monotonic() - t0, 2)
        res["drain_seconds"] = round(drained, 2)
        await asyncio.sleep(2)
        stop.set()
        await t
        res["traffic"] = out
        # online backup while running
        t0 = time.monotonic()
        backup = Path(s.dir) / "backup.db"
        with sqlite3.connect(s.db) as src, sqlite3.connect(backup) as dst:
            src.backup(dst)
        res["backup_seconds"] = round(time.monotonic() - t0, 3)
        res["backup_mb"] = round(backup.stat().st_size / 1e6, 2)
        del b
        # disaster: the live file is gone; restore the backup and reconcile it
        t0 = time.monotonic()
        led = Ledger(str(backup))
        res["restored_reconcile"] = led.reconcile()
        led.db.close()
        res["restore_seconds"] = round(time.monotonic() - t0, 3)
    print(json.dumps(res))
    Path("infra/dr_drill.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
