import asyncio
import random
import time

import pytest

from gateway.engine import Engine
from gateway.ledger import BudgetExceeded
from gateway.providers import Delta, Fake
from gateway.reliability import Breaker, Bulkhead, RetryBudget, backoff
from gateway.types import GatewayError, ProviderError
from tests.helpers import DOWN, M, call, clean, new_ledger


class Seq:
    """Each call uses the next script; the last repeats."""

    def __init__(self, *scripts):
        self.scripts, self.calls = list(scripts), 0

    async def stream(self, req):
        s = self.scripts[min(self.calls, len(self.scripts) - 1)]
        self.calls += 1
        async for d in Fake(*s).stream(req):
            yield d


async def text(gen):
    return "".join([d.text async for d in gen])


RL = ProviderError("rate_limited", True, 0.05)


async def test_same_model_retry_after_retry_after(ledger):
    p = Seq([RL], ["ok"])
    t = time.monotonic()
    assert await text(Engine([M("a", p)], ledger).run(call(), [])) == "ok"
    assert p.calls == 2 and time.monotonic() - t >= 0.05
    clean(ledger)


async def test_retry_after_longer_than_deadline_is_not_waited(ledger):
    p = Seq([ProviderError("rate_limited", True, 30.0)], ["ok"])
    t = time.monotonic()
    with pytest.raises(GatewayError, match="all_models"):
        await text(Engine([M("a", p)], ledger).run(call(1.0), []))
    assert p.calls == 1 and time.monotonic() - t < 0.5


async def test_not_retryable_is_not_retried(ledger):
    p, q = Seq([ProviderError("rejected", False)]), Fake("x")
    with pytest.raises(GatewayError, match="provider_rejected"):
        await text(Engine([M("a", p), M("b", q, price=2_000_000)], ledger).run(call(), []))
    assert p.calls == 1 and q.calls == 0


async def test_retry_storm_is_capped(ledger):
    """Total outage, 300 requests, up to 5 attempts each: extra attempts stay under budget."""
    p = Fake(DOWN)
    b = RetryBudget(ratio=0.1, burst=10)
    e = Engine([M("a", p, breaker=Breaker(min_calls=10**9))], ledger, 5, retry_budget=b,
               rng=random.Random(1))
    e.retries = b

    async def one():
        with pytest.raises(GatewayError):
            await text(e.run(call(), []))
    await asyncio.gather(*(one() for _ in range(300)))
    assert p.calls <= 300 + 10 + 0.1 * 300
    clean(ledger)


def test_backoff_is_jittered_and_capped():
    rng = random.Random(1)
    xs = [backoff(n, rng) for n in range(20) for _ in range(20)]
    assert max(xs) <= 2.0 and len(set(xs)) > 300


async def test_breaker_is_per_model(ledger):
    a = M("a", Fake(DOWN), breaker=Breaker(min_calls=2))
    b = M("b", Fake("x"), price=2_000_000, breaker=Breaker(min_calls=2))
    e = Engine([a, b], ledger)
    for _ in range(5):
        assert await text(e.run(call(), [])) == "x"
    assert a.breaker.state == "open" and b.breaker.state == "closed"
    assert a.provider.calls == 2  # open breaker stops calls, and skipping costs no retry budget
    tr = []
    await text(e.run(call(), tr))
    assert tr[0] == {"model": "a", "outcome": "breaker_open"}
    clean(ledger)


def test_breaker_needs_three_probes():
    now = [0.0]
    b = Breaker(min_calls=1, probes=3, clock=lambda: now[0])
    b.record(False)
    now[0] = 11
    for _ in range(2):
        assert b.allow()
        b.record(True)
        assert b.state == "half_open"
    assert b.allow()
    b.record(True)
    assert b.state == "closed"


async def test_half_open_lets_one_probe_through(ledger):
    now = [0.0]
    m = M("a", Seq([DOWN], [0.05, "x"]), breaker=Breaker(min_calls=1, clock=lambda: now[0]))
    e = Engine([m], ledger, 1)
    with pytest.raises(GatewayError):
        await text(e.run(call(), []))
    now[0] = 11
    r = await asyncio.gather(*(text(e.run(call(), [])) for _ in range(10)),
                             return_exceptions=True)
    assert r.count("x") == 1 and m.provider.calls == 2


async def test_bulkhead_isolates_slow_model(ledger):
    slow = M("a", Fake(0.2, "slow"), bulkhead=Bulkhead(2))
    e = Engine([slow, M("b", Fake("fast"), price=2_000_000)], ledger)
    r = await asyncio.gather(*(text(e.run(call(), [])) for _ in range(6)))
    assert r.count("slow") == 2 and r.count("fast") == 4 and slow.bulkhead.used == 0


async def test_idle_gap_after_content_is_not_a_fallback(ledger):
    b = Fake("other")
    e = Engine([M("a", Fake("half", 5.0), idle_timeout=0.03), M("b", b, price=2_000_000)], ledger)
    got = []
    with pytest.raises(GatewayError, match="stream_interrupted"):
        async for d in e.run(call(), []):
            got.append(d.text)
    assert got == ["half"] and b.calls == 0
    clean(ledger)


async def test_tool_call_counts_as_content(ledger):
    tc = Delta(tool_calls=[{"index": 0, "id": "c", "function": {"name": "f", "arguments": ""}}])
    b = Fake("other")
    e = Engine([M("a", Fake(tc, DOWN)), M("b", b, price=2_000_000)], ledger)
    with pytest.raises(GatewayError, match="stream_interrupted"):
        [d async for d in e.run(call(), [])]
    assert b.calls == 0


async def test_capability_fallback_skips_models_without_the_feature(ledger):
    a = M("a", Fake("x"), caps=frozenset())
    c = call()
    c.req.tools = [{"type": "function", "function": {"name": "f"}}]
    with pytest.raises(GatewayError, match="no_eligible_model"):
        await text(Engine([a], ledger).run(c, []))


async def test_context_window_is_a_hard_filter(ledger):
    with pytest.raises(GatewayError, match="no_eligible_model"):
        await text(Engine([M("a", Fake("x"), context=20)], ledger).run(call(), []))


async def test_second_attempt_needs_its_own_hold(tmp_path):
    led = new_ledger(tmp_path, 150)
    with pytest.raises(BudgetExceeded):  # 1st hold 100, charged input, 2nd cannot be covered
        await text(Engine([M("a", Fake(DOWN)), M("b", Fake("x"), price=2_000_000)], led).run(
            call(), []))
    clean(led)


async def test_cancel_during_reserve_returns_the_money(ledger):
    import threading
    gate = threading.Event()
    ledger.db.submit(lambda db: gate.wait(5))  # stall the writer
    t = asyncio.create_task(text(Engine([M("a", Fake("x"))], ledger).run(call(), [])))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    gate.set()
    await asyncio.sleep(0.05)
    assert ledger.balance("held:t") == 0 and ledger.balance("spend:t") == 0
    clean(ledger)


async def test_slow_database_does_not_block_the_event_loop(ledger):
    import threading
    gate = threading.Event()
    ledger.db.submit(lambda db: gate.wait(5))
    t = asyncio.create_task(text(Engine([M("a", Fake("x"))], ledger).run(call(), [])))
    worst, last = 0.0, time.monotonic()
    for _ in range(50):
        await asyncio.sleep(0.005)
        worst, last = max(worst, time.monotonic() - last - 0.005), time.monotonic()
    gate.set()
    assert await t == "x" and worst < 0.1


async def test_hold_outlives_the_deadline(ledger):
    e = Engine([M("a", Fake("x", 0.2, "y"))], ledger)
    g = e.run(call(2.0), [])
    await anext(g)
    assert ledger.sweep(time.time() + 2.0 + 30) == 0  # past the deadline, inside the grace
    await g.aclose()
    clean(ledger)


async def test_late_settle_after_sweep_never_charges_twice(ledger):
    e = Engine([M("a", Fake("x", 0.1, "y"))], ledger)
    g = e.run(call(), [])
    await anext(g)
    assert ledger.sweep(1e12) == 1
    spent = ledger.balance("spend:t")
    assert await text(g) == "y"
    assert ledger.balance("spend:t") == spent
    clean(ledger)
    with ledger.tx() as db:
        assert ("orphaned_hold",) in db.execute("SELECT reason FROM recon").fetchall()
        assert db.execute("SELECT count(*) FROM outbox WHERE body LIKE '%\"late_settle\": true%'"
                          ).fetchone()[0] == 1


async def test_outage_after_a_healthy_period_loses_nothing(ledger):
    """Found by bench/gameday.py: 60 good calls in the window kept the breaker closed while the
    retry budget ran dry, and 16% of requests failed although a healthy model existed."""
    a = M("a", Fake("x"), breaker=Breaker(probes=3))
    e = Engine([a, M("b", Fake("y"), price=2_000_000)], ledger, 3)
    for _ in range(60):
        await text(e.run(call(), []))
    a.provider = Fake(DOWN)
    assert [await text(e.run(call(), [])) for _ in range(150)] == ["y"] * 150
    assert a.provider.calls <= 12


async def test_fallbacks_are_capped_too(ledger):
    p, q = Fake(DOWN), Fake(DOWN)
    e = Engine([M("a", p, breaker=Breaker(min_calls=10**9)),
                M("b", q, price=2_000_000, breaker=Breaker(min_calls=10**9))], ledger, 2)
    for _ in range(200):
        with pytest.raises(GatewayError):
            await text(e.run(call(), []))
    assert p.calls == 200 and q.calls <= 100 + 200
    e.fallbacks.level = e.fallbacks.ratio = 0
    with pytest.raises(GatewayError):
        await text(e.run(call(), []))
    assert q.calls == 200


async def test_availability_with_one_provider_down(ledger):
    """PLAN target: 99.9% for requests that have a valid fallback."""
    a = M("a", Fake(DOWN), breaker=Breaker(probes=3))
    e = Engine([a, M("b", Fake("x"), price=2_000_000)], ledger, 3)
    ok = 0
    for _ in range(100):
        r = await asyncio.gather(*(text(e.run(call(), [])) for _ in range(10)),
                                 return_exceptions=True)
        ok += r.count("x")
    assert ok / 1000 >= 0.999
