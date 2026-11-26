import random
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gateway.ledger import BudgetExceeded, Ledger
from tests.helpers import new_ledger


def test_entries_cannot_be_edited(ledger):
    for sql in ("UPDATE entry SET amount=0", "DELETE FROM entry"):
        with pytest.raises(sqlite3.IntegrityError), ledger.tx() as db:
            db.execute(sql)


@settings(max_examples=25, deadline=None)
@given(st.lists(st.tuples(st.sampled_from("rsxf"), st.integers(0, 6), st.integers(0, 400)),
                max_size=40))
def test_any_history_balances_and_respects_the_cap(tmp_path_factory, ops):
    led = new_ledger(tmp_path_factory.mktemp("l"), 1000)
    funded, live = 1000, {}
    for n, (op, i, amount) in enumerate(ops):
        if op == "r":
            try:
                before = led.balance("avail:t")
                led.reserve(f"{n}", "t", amount)
                live[i] = (f"{n}", amount)
                assert amount <= before
            except BudgetExceeded:
                assert amount > before
        elif op == "s" and i in live:
            led.settle(live[i][0], min(amount, live[i][1]))
            led.settle(live[i][0], 999)  # duplicate is ignored
        elif op == "x":
            led.sweep(0)  # nothing has expired
        elif op == "f" and amount:
            led.fund(f"f{n}", "t", amount)
            funded += amount
        assert all(v == 0 for v in led.reconcile().values())
        assert led.balance("avail:t") >= 0
        assert sum(led.balance(f"{a}:t") for a in ("avail", "held", "spend")) == funded
    led.db.close()


def test_snapshots_match_full_scan(tmp_path):
    led = new_ledger(tmp_path, 10**9)
    for i in range(700):
        led.submit_reserve(str(i), "t", 10)
        led.submit_settle(str(i), 3)
    assert led.balance("avail:t") == 10**9 - 2100
    with led.tx() as db:
        assert db.execute("SELECT count(*) FROM snapshot").fetchone()[0] >= 1
    assert all(v == 0 for v in led.reconcile().values())
    assert led.balance("avail:t") == 10**9 - 2100
    led.db.close()


def test_two_processes_worth_of_writers_spend_the_last_coin_once(tmp_path):
    a = new_ledger(tmp_path, 1000)
    b = Ledger(a.path)

    def go(i):
        try:
            (a if i % 2 else b).reserve(f"r{i}", "t", 100)
            return 1
        except BudgetExceeded:
            return 0
    with ThreadPoolExecutor(16) as ex:
        assert sum(ex.map(go, range(64))) == 10
    assert all(v == 0 for v in a.reconcile().values())


def test_refund_and_tenant_isolation(ledger):
    ledger.fund("2", "u", 50)
    ledger.reserve("r", "t", 100)
    ledger.settle("r", 60)
    ledger.refund("x", "t", 60)
    assert ledger.balance("spend:t") == 0 and ledger.balance("avail:u") == 50
    assert all(v == 0 for v in ledger.reconcile().values())


def test_reconcile_detects_tampering(ledger):
    with ledger.tx() as db:
        db.execute("INSERT INTO entry VALUES ('ghost','avail:t',5)")
    r = ledger.reconcile()
    assert r["total"] == 5 and r["unbalanced_tx"] == 1 and r["entries_without_txn"] == 1


def test_group_commit_isolates_failures(ledger):
    fs = [ledger.submit_reserve(f"r{i}", "t", 10**12 if i % 2 else 1) for i in range(40)]
    ok = [f.exception() is None for f in fs]
    assert ok == [i % 2 == 0 for i in range(40)]
    assert all(v == 0 for v in ledger.reconcile().values())


def test_settle_survives_backpressure(tmp_path):
    led = new_ledger(tmp_path)
    led.reserve("r", "t", 10)
    led.db.max_queue = 0
    from gateway.db import Unavailable
    with pytest.raises(Unavailable):
        led.reserve("r2", "t", 10)
    led.settle("r", 1)
    led.db.max_queue = 100
    assert led.balance("held:t") == 0


def test_random_soak(tmp_path):
    led, rng = new_ledger(tmp_path, 50_000), random.Random(5)
    t = time.time()
    for i in range(300):
        try:
            led.reserve(f"{i}", "t", rng.randrange(1000))
        except BudgetExceeded:
            pass
        if rng.random() < 0.7:
            led.settle(str(rng.randrange(i + 1)), rng.randrange(500))
    led.sweep(t + 10_000)
    assert led.balance("held:t") == 0 and all(v == 0 for v in led.reconcile().values())
