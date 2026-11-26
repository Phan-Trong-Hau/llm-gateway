import asyncio
import time

import pytest

from bench.sim_overload import goodput, noisy
from gateway.overload import AdaptiveLimit
from gateway.scheduler import Scheduler
from gateway.types import GatewayError


async def drain_order(s, jobs):
    """jobs: (tenant, cost, weight, priority). Returns grant order with one slot."""
    order = []
    await s.acquire("hold", 1)

    async def one(t, c, w, p):
        await s.acquire(t, c, w, p)
        order.append(t)
        s.release()
    ts = [asyncio.create_task(one(*j)) for j in jobs]
    await asyncio.sleep(0)
    s.release()
    await asyncio.gather(*ts)
    return order


async def test_drr_interleaves_tenants():
    s = Scheduler(lambda: 1, quantum=10)
    o = await drain_order(s, [("noisy", 10, 1, 0)] * 20 + [("quiet", 10, 1, 0)] * 3)
    assert max(i for i, t in enumerate(o) if t == "quiet") <= 6
    assert s.inflight == 0 and s.queued() == 0


async def test_drr_counts_tokens_not_requests():
    s = Scheduler(lambda: 1, quantum=10)
    o = await drain_order(s, [("big", 100, 1, 0)] * 5 + [("small", 10, 1, 0)] * 30)
    assert o[:22].count("small") >= 18  # about ten small per big


async def test_weights():
    s = Scheduler(lambda: 1, quantum=10)
    o = await drain_order(s, [("a", 10, 3, 0)] * 30 + [("b", 10, 1, 0)] * 30)
    assert 2.0 <= o[:24].count("a") / o[:24].count("b") <= 4.0


async def test_priority_is_capped():
    s = Scheduler(lambda: 1, quantum=10, high_share=4)
    o = await drain_order(s, [("hi", 10, 1, 1)] * 40 + [("lo", 10, 1, 0)] * 8)
    assert o[:40].count("lo") >= 7  # one in five


async def test_queue_is_bounded_and_low_priority_sheds_first():
    s = Scheduler(lambda: 1, max_queue=8, per_tenant=100)
    await s.acquire("h", 1)
    ts = [asyncio.create_task(s.acquire(f"t{i}", 1)) for i in range(4)]
    await asyncio.sleep(0)
    with pytest.raises(GatewayError) as e:
        await s.acquire("x", 1)
    assert e.value.status == 503 and e.value.retry_after >= 1
    ts.append(asyncio.create_task(s.acquire("x", 1, priority=1)))
    await asyncio.sleep(0)
    assert s.queued() == 5
    for t in ts:
        t.cancel()
    await asyncio.gather(*ts, return_exceptions=True)
    assert s.queued() == 0 and s.inflight == 1


async def test_noisy_tenant_cannot_occupy_the_shared_queue():
    """Found by bench/gameday.py: the quiet tenant got 503 because the queue was full of noise."""
    s = Scheduler(lambda: 1, max_queue=20, per_tenant=100)
    await s.acquire("h", 1)
    noisy = [asyncio.create_task(s.acquire("noisy", 1)) for _ in range(30)]
    await asyncio.sleep(0)
    quiet = [asyncio.create_task(s.acquire("quiet", 1)) for _ in range(3)]
    await asyncio.sleep(0.01)
    assert s.queued() <= 11 and not any(q.done() for q in quiet)
    assert sum(t.done() for t in noisy) == 23
    for _ in range(12):
        s.release()
        await asyncio.sleep(0)
    await asyncio.gather(*quiet)
    await asyncio.gather(*noisy, return_exceptions=True)
    assert s.inflight == 0 or s.queued() == 0


async def test_early_shed_uses_littles_law():
    s = Scheduler(lambda: 1)
    await s.acquire("h", 1)
    s.service = 10.0
    t = time.monotonic()
    with pytest.raises(GatewayError):
        await s.acquire("x", 1, deadline=time.monotonic() + 1)
    assert time.monotonic() - t < 0.05


async def test_wait_timeout_and_cancel_race_do_not_leak_slots():
    s = Scheduler(lambda: 1, max_wait=0.03)
    await s.acquire("h", 1)
    with pytest.raises(GatewayError):
        await s.acquire("x", 1)
    t = asyncio.create_task(s.acquire("y", 1))
    await asyncio.sleep(0)
    s.release()  # grants y
    t.cancel()   # in the same tick
    await asyncio.gather(t, return_exceptions=True)
    assert s.inflight == 0 or (t.done() and not t.cancelled())


async def test_limit_shrinking_below_inflight_is_safe():
    lim = [3]
    s = Scheduler(lambda: lim[0])
    for _ in range(3):
        await s.acquire("t", 1)
    lim[0] = 1
    w = asyncio.create_task(s.acquire("t", 1))
    await asyncio.sleep(0)
    s.release()
    s.release()
    await asyncio.sleep(0)
    assert not w.done()
    s.release()
    await w
    s.release()


def test_adaptive_moves_both_ways():
    now = [0.0]
    a = AdaptiveLimit(initial=20, low=2, clock=lambda: now[0])
    for _ in range(100):
        a.observe("m", 0.1, 20)
    up = a.value
    assert up > 20
    for _ in range(100):
        now[0] += 0.3
        a.observe("m", 0.5, 20)
    assert a.value == 2
    for _ in range(200):  # a lasting change is accepted slowly, 10% per window
        now[0] += 5
        a.observe("m", 0.5, 20)
    assert a.value > 2


def test_adaptive_idle_does_not_grow():
    a = AdaptiveLimit(initial=20)
    for _ in range(100):
        a.observe("m", 0.1, 1)
    assert a.value == 20


def test_two_models_have_their_own_baseline():
    a = AdaptiveLimit(initial=20)
    for _ in range(20):
        a.observe("fast", 0.01, 1)
        a.observe("slow", 1.0, 1)
    assert a.value == 20


def test_noisy_tenant_does_not_starve_quiet_in_simulation():
    r = noisy(seed=1)
    assert r["drr_quiet_p95"] < r["fifo_quiet_p95"] / 3
    assert r["drr_quiet_p95"] <= r["alone_quiet_p95"] + 2 * r["service"]


def test_goodput_holds_at_twice_capacity_in_simulation():
    r = goodput(seed=1)
    assert r["controlled"]["2.0"] >= 0.9 * r["controlled"]["1.0"]
    assert r["naive"]["2.0"] < 0.5 * r["naive"]["1.0"]
