"""Real SIGKILL at each stage of a request, then recovery from the files alone."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time

import pytest

import gateway.db as dbm
from gateway.crypto import Box
from gateway.db import Database
from gateway.events import Outbox, SqliteSink, Worker
from gateway.idempotency import Conflict, Idempotency
from gateway.ledger import Ledger
from tests.helpers import MASTER

CHILD = """
import asyncio, os, signal, sys
sys.path.insert(0, {root!r})
from tests.helpers import *
from gateway.providers import Fake, Delta
from gateway.idempotency import Idempotency
from gateway.crypto import Box
from gateway.events import Outbox
import gateway.ledger as L
stage, path = sys.argv[1], sys.argv[2]
die = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)
led = Ledger(path)
class P:
    async def stream(self, req):
        if stage == "before_provider": die()
        yield Delta("a")
        if stage == "mid_stream": die()
        yield Delta("b")
if stage == "after_claim":
    led.submit_reserve = die
if stage == "before_settle":
    led.submit_settle = die
idem = Idempotency(led.db, Box(MASTER))
if stage == "after_settle":
    idem.finish = die
sv = services(led, M("a", P()), idem=idem, outbox=Outbox(led.db))
async def go():
    async with client(sv) as c:
        await c.post(URL, json=body(), headers={{"Idempotency-Key": "k"}})
    await sv.drain()
asyncio.run(go())
led.db.close()
if stage == "none": print("done")
"""


@pytest.mark.parametrize("stage", ["after_claim", "before_provider", "mid_stream",
                                   "before_settle", "after_settle", "none"])
def test_kill_at_each_stage(tmp_path, stage):
    path = str(tmp_path / "l.db")
    led = Ledger(path)
    led.fund("1", "t", 10_000_000)
    led.db.close()
    code = CHILD.format(root=os.getcwd())
    p = subprocess.run([sys.executable, "-c", code, stage, path], check=False,
                       capture_output=True, timeout=60)
    assert p.returncode == (0 if stage == "none" else -signal.SIGKILL), p.stderr.decode()[-500:]
    led = Ledger(path)
    swept = led.sweep(time.time() + 1000)
    assert swept == (1 if stage in ("before_provider", "mid_stream", "before_settle") else 0)
    r = led.reconcile()
    assert all(v == 0 for v in r.values()), r
    assert led.balance("held:t") == 0
    assert (led.balance("spend:t") > 0) == (stage != "after_claim")
    with led.tx() as db:
        n = db.execute("SELECT count(*) FROM outbox WHERE kind='attempt'").fetchone()[0]
    assert n == (0 if stage == "after_claim" else 1)  # exactly one money event per attempt

    async def again():
        i = Idempotency(led.db, Box(MASTER), clock=lambda: time.time() + 1000)
        # raw body must match what the child sent
        raw = json.dumps({"messages": [{"role": "user", "content": "hi"}]},
                         ensure_ascii=False, separators=(",", ":")).encode()
        return await i.begin("t", "", "k", raw, 5)
    if stage == "none":
        assert asyncio.run(again()).replay["text"] == "ab"
    else:
        with pytest.raises(Conflict, match="outcome_unknown"):
            asyncio.run(again())
    led.db.close()


WRITER = """
import sys
sys.path.insert(0, {root!r})
from gateway.db import Database
from gateway.events import Outbox
o, n = Outbox(Database(sys.argv[1])), 0
while True:
    fs = [(i, o.submit("e", {{"n": i}}, money=True, event_id=f"e{{i}}")) for i in range(n, n+20)]
    for i, f in fs:
        f.result(); print(i, flush=True)
    n += 20
"""


def test_kill_loses_no_acknowledged_event(tmp_path):
    path = str(tmp_path / "o.db")
    total = 0
    for round_ in range(3):
        p = subprocess.Popen([sys.executable, "-c", WRITER.format(root=os.getcwd()), path],
                             stdout=subprocess.PIPE)
        time.sleep(0.6)
        p.kill()
        acked = {int(x) for x in p.communicate()[0].decode().split("\n")[:-1] if x}
        db = Database(path)
        have = {r[0] for r in db.call(lambda d: d.execute("SELECT id FROM outbox").fetchall())}
        db.close()
        assert acked and {f"e{i}" for i in acked} <= have
        total += len(acked)
        os.remove(path)
        for x in ("-wal", "-shm"):
            if os.path.exists(path + x):
                os.remove(path + x)
    assert total > 100


async def test_worker_is_at_least_once_with_idempotent_sink(tmp_path):
    db = Database(str(tmp_path / "o.db"))
    o, sink = Outbox(db), SqliteSink(str(tmp_path / "s.db"))
    for i in range(50):
        o.submit("e", {"n": i}, event_id=f"e{i}").result()
    w = Worker(db, sink, batch=20)
    real = db.run

    async def crash_before_ack(fn, critical=False):
        if critical:
            raise RuntimeError("killed between delivery and ack")
        return await real(fn)
    db.run = crash_before_ack
    with pytest.raises(RuntimeError):
        await w.drain_once()
    db.run = real
    while await w.drain_once():
        pass
    assert sink.con.execute("SELECT count(*), count(DISTINCT id) FROM event").fetchone() == (50, 50)
    assert db.call(lambda d: d.execute("SELECT count(*) FROM outbox").fetchone()[0]) == 0
    assert sink.compact(-1, str(tmp_path / "arc")) == 50
    import gzip
    import pathlib
    f = next(pathlib.Path(tmp_path / "arc").iterdir())
    assert len(gzip.open(f, "rt").read().splitlines()) == 50
    db.close()


async def test_sink_down_keeps_events_and_worker_survives(tmp_path):
    db = Database(str(tmp_path / "o.db"))
    o = Outbox(db)
    o.submit("e", {}).result()

    class Bad:
        ok = False

        def write(self, rows):
            if not self.ok:
                raise OSError
            self.got = rows
    s = Bad()
    w = Worker(db, s, interval=0.01)
    t = asyncio.create_task(w.run())
    await asyncio.sleep(0.1)
    assert w.failures >= 1
    s.ok = True
    await asyncio.sleep(1)
    assert len(s.got) == 1
    t.cancel()
    db.close()


def test_full_outbox_stops_intake_before_losing_money_events(tmp_path):
    led = Ledger(str(tmp_path / "l.db"), max_outbox=3)
    led.fund("1", "t", 10_000)
    o = Outbox(led.db, soft_cap=2)
    led.reserve("r", "t", 100)
    for i in range(6):
        o.submit("trace", {"i": i}).result()
    assert o.dropped == 3
    o.submit("m", {}, money=True).result()
    with pytest.raises(dbm.Unavailable):
        led.reserve("r2", "t", 100)
    led.submit_settle("r", 10, {"x": 1}).result()  # money events still get in
    led.db.close()


def test_disk_full_fails_closed_and_recovers(tmp_path, monkeypatch):
    """SQLite's page limit gives the same SQLITE_FULL as a full disk."""
    path = str(tmp_path / "l.db")
    led = Ledger(path)
    led.fund("1", "t", 10_000_000)
    led.db.close()
    real = dbm.connect

    def tiny(p):
        c = real(p)
        c.execute(f"PRAGMA max_page_count={c.execute('PRAGMA page_count').fetchone()[0] + 2}")
        return c
    monkeypatch.setattr(dbm, "connect", tiny)
    led, ok = Ledger(path), 0
    with pytest.raises(dbm.Unavailable):
        for i in range(5000):
            led.reserve(f"x{i}", "t", 1)
            ok += 1
    led.db.close()
    monkeypatch.setattr(dbm, "connect", real)
    led = Ledger(path)
    assert led.balance("held:t") == ok  # exactly the acknowledged ones
    led.reserve("after", "t", 1)
    assert all(v == 0 for v in led.reconcile().values())
    led.db.close()


def test_dead_connection_is_reported_and_reopened(tmp_path):
    led = Ledger(str(tmp_path / "l.db"))
    led.fund("1", "t", 100)
    with pytest.raises(dbm.Unavailable):
        led.db.call(lambda db: db.close())  # kill the connection under the writer
    led.reserve("b", "t", 1)
    led.db.close()
