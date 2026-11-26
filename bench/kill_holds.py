"""SIGKILL a child at a random point of reserve/settle, N times; then sweep and reconcile."""

import argparse
import json
import os
import random
import signal
import sqlite3
import tempfile
import time

from gateway.db import connect
from gateway.ledger import Ledger, balance, post


def child(path: str, i: int, seed: int) -> None:
    """Same statements as Ledger, without threads, with a kill point between any two."""
    rng = random.Random(seed * 1_000_003 + i)
    stop, step = rng.randrange(9), [0]

    def point():
        if step[0] == stop:
            os.kill(os.getpid(), signal.SIGKILL)
        step[0] += 1
    db = connect(path)
    point()
    db.execute("BEGIN IMMEDIATE")
    if balance(db, "avail:t") < 10:
        os._exit(0)
    post(db, f"reserve:{i}", ("avail:t", -10), ("held:t", 10))
    point()
    db.execute("INSERT INTO hold VALUES (?,?,?,?,'open','{}')",
               (str(i), "t", 10, time.time() + 300))
    point()
    db.execute("COMMIT")
    point()
    db.execute("BEGIN IMMEDIATE")
    point()
    Ledger._settle(db, str(i), rng.randrange(11))
    point()
    db.execute("COMMIT")
    point()
    os._exit(0)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--n", type=int, default=10_000)
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--workers", type=int, default=4)
    a.add_argument("--dir", default="")
    o = a.parse_args()
    d = o.dir or tempfile.mkdtemp(prefix="kill-", dir=os.environ.get("TMPDIR"))
    path = os.path.join(d, "k.db")
    led = Ledger(path)
    led.fund("1", "t", o.n * 10)
    led.db.close()
    t, live, killed, i = time.monotonic(), set(), 0, 0
    while i < o.n or live:
        while i < o.n and len(live) < o.workers:
            pid = os.fork()
            if pid == 0:
                try:
                    child(path, i, o.seed)
                except sqlite3.OperationalError:
                    os._exit(3)  # lock wait timed out
                finally:
                    os._exit(4)
            live.add(pid)
            i += 1
        pid, st = os.wait()
        live.discard(pid)
        killed += os.WIFSIGNALED(st)
        if os.WIFEXITED(st) and os.WEXITSTATUS(st):
            raise SystemExit(f"child failed {st}")
    led = Ledger(path)
    with led.tx() as db:
        before = db.execute("SELECT state, count(*) FROM hold GROUP BY state").fetchall()
    swept = led.sweep(time.time() + 1000)
    rec, held = led.reconcile(), led.balance("held:t")
    led.db.close()
    out = {"children": o.n, "sigkilled": killed, "holds_before_sweep": dict(before),
           "swept": swept, "held_after": held, "reconcile": rec,
           "seconds": round(time.monotonic() - t, 1)}
    print(json.dumps(out))
    if held or any(rec.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
