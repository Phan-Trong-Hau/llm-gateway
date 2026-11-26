import asyncio
import os
import signal
import subprocess
import sys
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gateway.limits import BUCKET, WINDOW, Limits, RedisGate, SlidingWindow
from gateway.limits.local import TokenBucket, TokenQuota
from tests.helpers import REDIS


@settings(max_examples=200, deadline=None)
@given(st.lists(st.floats(0, 3), max_size=60))
def test_bucket_never_exceeds_rate_plus_burst(gaps):
    now = [0.0]
    b = TokenBucket(2, 5, lambda: now[0])
    got = 0
    for g in gaps:
        now[0] += g
        got += b.take("k")
        assert got <= 5 + 2 * now[0] + 1e-6


@settings(max_examples=200, deadline=None)
@given(st.lists(st.floats(0, 1), max_size=80))
def test_window_never_exceeds_limit_in_any_interval(gaps):
    now, times = [0.0], []
    w = SlidingWindow(3, 1.0, lambda: now[0])
    for g in gaps:
        now[0] += g
        if w.take("k"):
            times.append(now[0])
    for t in times:
        assert sum(t <= x < t + 1.0 for x in times) <= 3


def test_bucket_memory_is_bounded_and_clock_may_go_back():
    now = [100.0]
    b = TokenBucket(1, 1, lambda: now[0], max_keys=10)
    for i in range(1000):
        b.take(str(i))
    assert len(b.state) == 10
    now[0] = 50
    assert not b.take("999")


def test_quota_reserve_settle_expire():
    now = [0.0]
    q = TokenQuota(60, lambda: now[0])
    assert q.reserve("k", "a", 80, 100) and not q.reserve("k", "b", 30, 100)
    q.settle("k", "a", 10)
    assert q.reserve("k", "b", 30, 100) and q.used("k") == 40
    q.settle("k", "b", 0)
    assert q.used("k") == 10
    q.settle("k", "unknown", 5)
    now[0] = 61
    assert q.used("k") == 0


@pytest.fixture
async def gate(rds):
    g = RedisGate(REDIS, timeout=1.0)
    yield g
    await g.close()


async def test_lua_bucket_is_atomic_in_parallel(gate):
    rs = await asyncio.gather(*(gate.script(BUCKET, ["b"], [0.001, 50, 1]) for _ in range(400)))
    assert sum(v for ok, v in rs) == 50 and all(ok for ok, _ in rs)


async def test_lua_window_is_atomic_in_parallel(gate):
    rs = await asyncio.gather(*(gate.script(WINDOW, ["w"], [30, 60_000, f"m{i}"])
                                for i in range(200)))
    assert sum(v for _, v in rs) == 30


PROC = """
import asyncio, sys
sys.path.insert(0, {root!r})
from gateway.limits import Limits, RedisGate
async def go():
    l = Limits(RedisGate({url!r}, timeout=2.0)); n = 0
    for _ in range(100):
        n += await l.take("k", 0.001, 60)
    print(n, l.degraded_count)
asyncio.run(go())
"""


def test_several_processes_share_one_limit(rds):
    ps = [subprocess.Popen([sys.executable, "-c", PROC.format(root=os.getcwd(), url=REDIS)],
                           stdout=subprocess.PIPE) for _ in range(4)]
    out = [p.communicate(timeout=30)[0].decode().split() for p in ps]
    assert sum(int(a) for a, _ in out) == 60 and all(d == "0" for _, d in out)


async def test_redis_token_quota(gate, rds):
    lim = Limits(gate, window=0.3)
    assert await lim.reserve_tokens("k", "a", 80, 100)
    assert not await lim.reserve_tokens("k", "b", 30, 100)
    await lim.settle_tokens("k", "a", 10)
    assert await lim.reserve_tokens("k", "b", 30, 100)
    await lim.settle_tokens("k", "b", 0)
    await lim.settle_tokens("k", "b", 0)
    assert rds.get("tq:{k}:s") == b"10"
    await asyncio.sleep(0.35)
    assert await lim.reserve_tokens("k", "c", 100, 100)


async def test_redis_token_quota_parallel_never_exceeds(gate, rds):
    lim = Limits(gate)
    rs = await asyncio.gather(*(lim.reserve_tokens("k", f"r{i}", 7, 100) for i in range(100)))
    assert sum(rs) == 14 and rds.get("tq:{k}:s") == b"98"
    await asyncio.gather(*(lim.settle_tokens("k", f"r{i}", 0) for i in range(100)))
    assert rds.get("tq:{k}:s") == b"0" and rds.zcard("tq:{k}:z") == 0


async def test_uses_redis_clock_not_ours(gate, monkeypatch):
    lim = Limits(gate)
    assert await lim.take("k", 0.01, 1)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 86_400)
    assert not await lim.take("k", 0.01, 1)


async def test_script_reload_after_flush(gate, rds):
    lim = Limits(gate)
    assert await lim.take("k", 1, 5)
    rds.script_flush()
    assert await lim.take("k", 1, 5) and lim.degraded_count == 0


async def test_redis_down_uses_a_stricter_local_limit_quickly():
    g = RedisGate("redis://127.0.0.1:9299/0", timeout=0.1)  # nothing listens here
    lim = Limits(g, degraded=0.25)
    t = time.monotonic()
    n = sum([await lim.take("k", 0.001, 40) for _ in range(200)])
    assert n == 10 and time.monotonic() - t < 1.0
    assert await lim.reserve_tokens("k", "a", 25, 100)
    assert not await lim.reserve_tokens("k", "b", 1, 100)
    assert g.failures == 1  # its breaker stopped further attempts


async def test_hung_redis_is_bounded_by_the_timeout():
    async def hang(r, w):
        await asyncio.sleep(30)
    s = await asyncio.start_server(hang, "127.0.0.1", 0)
    g = RedisGate(f"redis://127.0.0.1:{s.sockets[0].getsockname()[1]}/0", timeout=0.1)
    t = time.monotonic()
    assert (await Limits(g).take("k", 1, 4)) is True
    assert time.monotonic() - t < 0.6
    await g.close()
    s.close()


def test_fork_kill_smoke(tmp_path):
    """The 10,000-kill run is bench/kill_holds.py; this keeps the mechanism under test."""
    r = subprocess.run([sys.executable, "-m", "bench.kill_holds", "--n", "60", "--dir",
                        str(tmp_path)], check=False, capture_output=True, timeout=60)
    assert r.returncode == 0, r.stdout.decode() + r.stderr.decode()
    assert signal.SIGKILL
