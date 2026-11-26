"""Start fakeprovider + gateway as separate processes on 92xx ports with throwaway data."""

import contextlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

from gateway.auth import KeyStore
from gateway.db import Database
from gateway.ledger import Ledger
from gateway.pricing import PriceBook

ROOT = pathlib.Path(__file__).parents[1]
REDIS = "redis://127.0.0.1:9279/0"
METRICS = "bench-metrics"


def wait(url):
    for _ in range(200):
        try:
            return urllib.request.urlopen(url, timeout=1).read()
        except OSError:
            time.sleep(0.05)
    raise SystemExit(f"not up: {url}")


def http(method, url, data=b"", token=""):
    r = urllib.request.Request(url, data or None, method=method)
    if token:
        r.add_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(r, timeout=5).read()


class Stack:
    def __init__(self, d, port, fports, redis, tenants, models, config, workers):
        self.dir, self.port, self.fports = pathlib.Path(d), port, fports
        self.db = str(self.dir / "g.db")
        self.redis, self.workers = redis, workers
        db = Database(self.db)
        ks, led, book, self.keys = KeyStore(db), Ledger(self.db, db), PriceBook(db), {}
        for t, cfg in tenants.items():
            ks.add_tenant(t)
            ks.add_app(f"{t}-app", t, **{"rate": 1e5, "burst": 1e5, "tpm": 10**9, **cfg})
            led.fund(t, t, 10**13)
            self.keys[t] = ks.issue(f"{t}-app")[1]
        self.cfg = {**config, "models": []}
        for i, m in enumerate(models):
            book.add(m["name"], 1_000_000 * (i + 1), 1_000_000 * (i + 1), 0, time.time() - 60, "x")
            self.cfg["models"].append({"kind": "openai", "local": True, "quality": 0.9,
                                       "model": "m", **m})
        db.close()
        (self.dir / "c.json").write_text(json.dumps(self.cfg))
        self.procs = []

    def start_fake(self, port, scenario=""):
        p = subprocess.Popen([sys.executable, "-m", "fakeprovider.server", "--port", str(port),
                              "--scenario", scenario], cwd=ROOT)
        self.procs.append(p)
        wait(f"http://127.0.0.1:{port}/stats")
        return p

    def start_gateway(self):
        env = {**os.environ, "GATEWAY_CONFIG": str(self.dir / "c.json"), "GATEWAY_DB": self.db,
               "GATEWAY_MASTER_KEY": "ab" * 32, "REDIS_URL": self.redis or "",
               "GATEWAY_PORT": str(self.port), "METRICS_TOKEN": METRICS, "DRAIN_SECONDS": "5", "GATEWAY_WORKERS": str(self.workers),
               "OTLP_ENDPOINT": os.environ.get("BENCH_OTLP", "")}
        self.gw = subprocess.Popen([sys.executable, "-m", "gateway.server.main"], cwd=ROOT, env=env,
                                   stderr=open(self.dir / "gw.log", "a"))
        self.procs.append(self.gw)
        wait(f"http://127.0.0.1:{self.port}/ready")
        return self.gw

    def scenario(self, port, s):
        http("PUT", f"http://127.0.0.1:{port}/scenario", s.encode() or b";")

    def stats(self, port):
        return json.loads(http("GET", f"http://127.0.0.1:{port}/stats"))

    def metrics(self):
        out = {}
        for line in http("GET", f"http://127.0.0.1:{self.port}/metrics",
                         token=METRICS).decode().splitlines():
            if line and line[0] != "#":
                k, _, v = line.rpartition(" ")
                out[k] = float(v)
        return out

    def pids(self):
        out = [self.gw.pid]
        for d in os.listdir("/proc"):
            with contextlib.suppress(OSError, ValueError), open(f"/proc/{int(d)}/stat") as f:
                if int(f.read().rsplit(")", 1)[1].split()[1]) in out[:1]:
                    out.append(int(d))
        return out

    def rss_mb(self):
        n = 0
        for p in self.pids():
            with contextlib.suppress(OSError), open(f"/proc/{p}/status") as f:
                # swapped pages count too: on a full machine RSS alone shrinks and hides growth
                n += sum(int(x.split()[1]) for x in f if x.startswith(("VmRSS", "VmSwap")))
        return round(n / 1000, 1)

    def fds(self):
        return sum(len(os.listdir(f"/proc/{p}/fd")) for p in self.pids())

    def stop(self):
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            try:
                p.wait(12)
            except subprocess.TimeoutExpired:
                p.kill()

    def reconcile(self):
        led = Ledger(self.db)
        with led.tx() as db:
            holds = db.execute("SELECT count(*) FROM hold WHERE state='open'").fetchone()[0]
            pend = db.execute("SELECT count(*) FROM outbox").fetchone()[0]
            reasons = dict(db.execute("SELECT reason,count(*) FROM recon GROUP BY reason"))
        r = {**led.reconcile(), "open_holds": holds, "outbox_pending": pend, "recon": reasons}
        led.db.close()
        return r


@contextlib.contextmanager
def stack(port=9200, fports=(9210,), redis=REDIS, tenants=None, scenarios=None, models=None,
          config=None, workers=1, model_kw=None):
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
        models = models or [{"name": f"m{i}", "base_url": f"http://127.0.0.1:{p}/v1",
                             "bulkhead": 2000, **(model_kw or {})} for i, p in enumerate(fports)]
        s = Stack(d, port, fports, redis, tenants or {"t": {}}, models,
                  config or {"scheduler": {"max_queue": 512, "per_tenant": 512},
                             "adaptive": {"initial": 512, "low": 8, "high": 1024}}, workers)
        try:
            for i, p in enumerate(fports):
                s.start_fake(p, (scenarios or {}).get(i, ""))
            s.start_gateway()
            yield s
        finally:
            s.stop()
