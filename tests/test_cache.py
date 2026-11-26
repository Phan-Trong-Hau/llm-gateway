import asyncio

import pytest

from gateway.auth import App, StaticKeys, key_hash
from gateway.cache import ExactCache, SingleFlight
from gateway.cache.semantic import SemanticCache, guarded, volatile
from gateway.crypto import Box
from gateway.limits import RedisGate
from gateway.providers import Delta, Fake
from tests.helpers import DOWN, MASTER, REDIS, URL, M, body, clean, client, services


@pytest.fixture
async def cache(rds):
    g = RedisGate(REDIS, timeout=1.0)
    yield ExactCache(g, Box(MASTER), "1")
    await g.close()


class Counter:
    """Answer differs on every call, so a hit is visible."""

    def __init__(self):
        self.n = 0

    async def stream(self, req):
        self.n += 1
        yield Delta(f"answer {self.n}")


def build(ledger, cache, *models, **kw):
    for t in ("u", "v"):
        ledger.fund(f"f{t}", t, 10_000_000)
    mk = {"rate": 1e5, "burst": 1e5, "tpm": 10**9, "cache": True}
    keys = StaticKeys({key_hash(k): App(t, id=a, **mk) for k, t, a in (
        ("k", "t", "a1"), ("k2", "t", "a2"), ("ku", "u", "a1"))})
    return services(ledger, *models, keys=keys, cache=cache, **kw)


def ask(c, text="hi", key="k", headers=None, **k):
    return c.post(URL, json=body(text, temperature=0, **k),
                  headers={"Authorization": f"Bearer {key}", **(headers or {})})


def content(r):
    return r.json()["choices"][0]["message"]["content"]


async def test_hit_costs_nothing(ledger, cache):
    sv = build(ledger, cache, M("a", Counter()))
    async with client(sv) as c:
        a = await ask(c)
        spent = ledger.balance("spend:t")
        b = await ask(c)
        assert content(a) == content(b) == "answer 1"
        assert (a.headers["x-cache"], b.headers["x-cache"]) == ("miss", "hit")
        assert ledger.balance("spend:t") == spent
        s = await ask(c, stream=True)
        assert "answer 1" in s.text and s.text.endswith("[DONE]\n\n")
    clean(ledger)


async def test_zero_leaks_between_tenants_apps_subjects(ledger, cache):
    sv = build(ledger, cache, M("a", Counter()))
    async with client(sv) as c:
        seen = set()
        for key in ("k", "k2", "ku"):
            for subj in ("", "s1", "s2"):
                h = {"X-Subject-Id": subj} if subj else {}
                seen.add(content(await ask(c, key=key, headers=h)))
        assert len(seen) == 9


@pytest.mark.parametrize("change", [
    {"max_tokens": 100}, {"top_p": 0.5}, {"seed": 3}, {"stop": "x"}, {"model": "auto-cheap"},
    {"response_format": {"type": "json_object"}},
    {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]},
    {"messages": [{"role": "user", "content": "hi "}]},
    {"messages": [{"role": "assistant", "content": "hi"}]},
])
async def test_every_parameter_is_in_the_key(ledger, cache, change):
    sv = build(ledger, cache, M("a", Counter()))
    async with client(sv) as c:
        assert content(await ask(c)) == "answer 1"
        assert content(await ask(c, **change)) == "answer 2"


TOOL = [{"type": "function", "function": {"name": "f"}}]


@pytest.mark.parametrize("kw,headers", [
    ({"tools": TOOL}, {}), ({}, {"Cache-Control": "no-store"}), ({"temperature": 0.7}, {}),
    ({"text": "gọi 0912345678"}, {}), ({}, {"X-Data-Class": "personal"})])
async def test_never_cached(ledger, cache, kw, headers, rds):
    sv = build(ledger, cache, M("a", Counter(), local=True))
    text = kw.pop("text", "hi")
    async with client(sv) as c:
        b = {**body(text, temperature=0), **kw}
        h = {"Authorization": "Bearer k", **headers}
        for i in (1, 2):
            assert content(await c.post(URL, json=b, headers=h)) == f"answer {i}"
    assert rds.keys("c:*") == []


async def test_encrypted_at_rest_and_not_movable(ledger, cache, rds):
    sv = build(ledger, cache, M("a", Fake("BIMAT")))
    async with client(sv) as c:
        await ask(c, "CAUHOI")
        keys = rds.keys("*")
        dump = b"".join(keys) + b"".join(rds.get(k) for k in keys if rds.type(k) == b"string")
        assert b"BIMAT" not in dump and b"CAUHOI" not in dump
        # copy tenant t's blob over tenant u's key: must be a miss, not a leak
        src = rds.keys("c:*")[0]
        await ask(c, "CAUHOI", key="ku")
        dst = next(k for k in rds.keys("c:*") if k != src)
        rds.set(dst, rds.get(src))
        sv.engine.models[0].provider = Fake("own answer")
        assert content(await ask(c, "CAUHOI", key="ku")) == "own answer"
        rds.set(src, b"garbage")
        assert content(await ask(c, "CAUHOI")) == "own answer"


async def test_failures_and_truncation_are_not_cached(ledger, cache, rds):
    sv = build(ledger, cache, M("a", Fake("half", DOWN)))
    async with client(sv) as c:
        assert (await ask(c)).status_code == 502
        sv.engine.models[0].provider = Fake("cut", Delta(finish="length"))
        assert (await ask(c)).json()["choices"][0]["finish_reason"] == "length"
    assert rds.keys("c:*") == []


async def test_single_flight(ledger, cache):
    p = Fake(0.1, "x")
    sv = build(ledger, cache, M("a", p))
    async with client(sv) as c:
        rs = await asyncio.gather(*(ask(c) for _ in range(20)))
    assert {content(r) for r in rs} == {"x"} and p.calls == 1
    clean(ledger)


async def test_followers_survive_a_failed_or_cancelled_leader(ledger, cache):
    class Flaky:
        n = 0

        async def stream(self, req):
            Flaky.n += 1
            if Flaky.n == 1:
                await asyncio.sleep(0.05)
                raise DOWN
            yield Delta("ok")
    sv = build(ledger, cache, M("a", Flaky()), engine_kw={"max_attempts": 1})
    async with client(sv) as c:
        rs = await asyncio.gather(*(ask(c) for _ in range(5)))
        assert sorted(r.status_code for r in rs) == [200] * 4 + [503]
        sv.engine.models[0].provider = Fake(0.3, "y")
        lead = asyncio.create_task(ask(c, "other"))
        await asyncio.sleep(0.05)
        follow = asyncio.create_task(ask(c, "other"))
        await asyncio.sleep(0.02)
        lead.cancel()
        assert content(await follow) == "y"
    assert not sv.flights.live
    clean(ledger)


async def test_erase_subject_and_tenant(ledger, cache):
    sv = build(ledger, cache, M("a", Counter()))
    h = {"X-Subject-Id": "s1"}
    async with client(sv) as c:
        await ask(c, headers=h)
        await ask(c)
        assert await cache.erase("t", "s1") == 1
        assert content(await ask(c, headers=h)) == "answer 3"
        assert content(await ask(c)) == "answer 2"
        await cache.erase("t")
        assert content(await ask(c)) == "answer 4"


async def test_erase_wins_over_an_answer_in_flight(ledger, cache, rds):
    sv = build(ledger, cache, M("a", Fake(0.15, "old")))
    async with client(sv) as c:
        t = asyncio.create_task(ask(c, headers={"X-Subject-Id": "s1"}))
        await asyncio.sleep(0.05)
        await cache.erase("t", "s1")
        await t
    assert rds.keys("c:*") == []


async def test_redis_down_is_only_a_miss(ledger):
    g = RedisGate("redis://127.0.0.1:9299/0", timeout=0.1)
    c_ = ExactCache(g, Box(MASTER), "1")
    sv = build(ledger, c_, M("a", Counter()))
    async with client(sv) as c:
        assert [content(await ask(c)) for _ in range(2)] == ["answer 1", "answer 2"]
    assert await c_.erase("t", "s") is None  # must not claim an erase that did not happen


async def test_single_flight_unit():
    sf = SingleFlight()
    done = sf.lead("k")
    f = sf.lead("k")
    done(5)
    assert await f == 5 and not sf.live


@pytest.mark.parametrize("a,b,ok", [
    ("Giá gói 10 là bao nhiêu", "Giá gói 20 là bao nhiêu", False),
    ("Có được hoàn tiền không", "Không được hoàn tiền à", True),  # same markers: a known limit
    ("Cách bật thông báo", "Cách tắt thông báo", False),
    ("Thủ đô của Pháp", "Thủ đô của Đức", False),
    ("Làm sao đổi mật khẩu", "Cách thay đổi mật khẩu", True),
    ("Thời tiết hôm nay", "Thời tiết hôm nay", False),
])
def test_semantic_guards(a, b, ok):
    assert guarded(a, b) is ok


def test_semantic_cache_isolation_threshold_and_bounds():
    v = {"một hai": [1, 0], "hai một": [0.99, 0.1], "xa": [0, 1]}
    s = SemanticCache(v.__getitem__, {"faq": 0.95}, per_ns=2)
    ns = ("t", "m", "sys", "p1")
    s.put(ns, "faq", "một hai", "A")
    assert s.get(ns, "faq", "hai một") == "A" and s.get(ns, "faq", "xa") is None
    assert s.get(("u", "m", "sys", "p1"), "faq", "hai một") is None
    assert s.get(("t", "m", "sys", "p2"), "faq", "hai một") is None
    assert s.get(ns, "chat", "hai một") is None  # class without a calibrated threshold
    s.erase_tenant("t")
    assert s.get(ns, "faq", "hai một") is None
    assert volatile("bây giờ là mấy giờ")
