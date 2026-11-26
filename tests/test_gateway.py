import asyncio
import random
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from gateway.app import App, create_app, key_hash
from gateway.engine import Call, Engine, Model, candidates
from gateway.ledger import BudgetExceeded, Ledger
from gateway.pii import mask
from gateway.providers import Delta, Fake, ModelRequest, OpenAICompatible, ProviderError
from gateway.reliability import Breaker, TokenBucket
from gateway.types import GatewayError

MSG = [{"role": "user", "content": "hi"}]
DOWN = ProviderError("http_503", True)


@pytest.fixture
def ledger(tmp_path):
    led = Ledger(str(tmp_path / "l.db"))
    led.fund("1", "t", 10_000_000)
    return led


def M(name, p, q=0.9, price=1_000_000, **k):
    return Model(name, p, q, price, price, **k)


def run(e, trace, deadline=5.0):
    call = Call("t", ModelRequest([dict(m) for m in MSG], 50), 0.5, False,
                time.monotonic() + deadline)
    return e.run(call, trace)


async def texts(gen):
    return [d.text async for d in gen if d.text]


def clean(led):
    with led.tx() as db:
        assert db.execute("SELECT coalesce(sum(amount),0) FROM entry").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM hold WHERE state='open'").fetchone()[0] == 0
    assert led.balance("held:t") == 0


async def test_fallback_before_content(ledger):
    tr = []
    e = Engine([M("a", Fake(DOWN)), M("b", Fake("x", "y"), price=2_000_000)], ledger)
    assert await texts(run(e, tr)) == ["x", "y"]
    assert [t["outcome"] for t in tr] == ["http_503", "ok"]
    clean(ledger)


async def test_no_fallback_after_content(ledger):
    b = Fake("other")
    e = Engine([M("a", Fake("half", DOWN)), M("b", b, price=2_000_000)], ledger)
    got = []
    with pytest.raises(GatewayError, match="stream_interrupted"):
        async for c in run(e, []):
            got.append(c.text)
    assert got == ["half"] and b.calls == 0
    clean(ledger)


async def test_client_disconnect_settles_and_closes(ledger):
    p = Fake("a", 10.0, "b")
    g = run(Engine([M("a", p)], ledger), [])
    assert (await anext(g)).text == "a"
    await g.aclose()
    assert p.closed == 1
    clean(ledger)


async def test_cancel_while_waiting(ledger):
    p = Fake(10.0, "b")

    async def consume():
        async for _ in run(Engine([M("a", p)], ledger), []):
            pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert p.closed == 1
    clean(ledger)


async def test_deadline(ledger):
    with pytest.raises(GatewayError, match="deadline"):
        [c async for c in run(Engine([M("a", Fake(5.0, "x"))], ledger), [], 0.05)]
    clean(ledger)


async def test_empty_200_is_failure(ledger):
    with pytest.raises(GatewayError, match="all_models"):
        [c async for c in run(Engine([M("a", Fake())], ledger), [])]
    clean(ledger)


async def test_half_open_probe_released_when_budget_denied(tmp_path):
    now = [0.0]
    b = Breaker(min_calls=1, clock=lambda: now[0])
    b.record(False)
    now[0] = 11
    e = Engine([M("a", Fake("x"), breaker=b)], Ledger(str(tmp_path / "x.db")))
    with pytest.raises(BudgetExceeded):
        [c async for c in run(e, [])]
    assert b.allow()


def test_constraints():
    ms = [M("cloud", None), M("free?", None, price=None), M("loc", None, local=True, price=9)]
    assert [m.name for m in candidates(ms, 0.5, True)] == ["loc"]
    assert "free?" not in [m.name for m in candidates(ms, 0, False)]


def test_breaker_cycle():
    now = [0.0]
    b = Breaker(min_calls=4, clock=lambda: now[0])
    for ok in (True, True, False, False):
        b.record(ok)
    assert not b.allow()
    now[0] = 11
    assert b.allow() and not b.allow()
    b.record(False)
    assert not b.allow()
    now[0] = 22
    assert b.allow()
    b.record(True)
    assert b.allow() and b.allow()


def test_bucket():
    now = [0.0]
    t = TokenBucket(1, 2, lambda: now[0])
    assert [t.take("a") for _ in range(3)] == [True, True, False] and t.take("b")
    now[0] = 1
    assert t.take("a") and not t.take("a")


def test_concurrent_reservations_never_overspend(tmp_path):
    led = Ledger(str(tmp_path / "l.db"))
    led.fund("1", "t", 1000)

    def go(i):
        try:
            led.reserve(str(i), "t", 100)
            return 1
        except BudgetExceeded:
            return 0

    with ThreadPoolExecutor(16) as ex:
        assert sum(ex.map(go, range(60))) == 10
    assert led.balance("avail:t") == 0 and led.balance("held:t") == 1000


def test_ledger_random_operations_stay_balanced(tmp_path):
    led, rng = Ledger(str(tmp_path / "l.db")), random.Random(3)
    led.fund("1", "t", 5000)
    for i in range(100):
        try:
            led.reserve(str(i), "t", rng.randrange(200))
        except BudgetExceeded:
            pass
        for _ in range(2):
            led.settle(str(rng.randrange(i + 1)), rng.randrange(100))
    led.sweep(now=1e12)
    clean(led)


@pytest.mark.parametrize("raw,out", [
    ("a@b.vn", "[EMAIL]"), ("gọi 0912 345 678 nhé", "gọi [PHONE] nhé"),
    ("+84912345678", "[PHONE]"), ("CCCD 001099012345", "CCCD [CCCD]"), ("năm 2024", "năm 2024"),
])
def test_pii(raw, out):
    assert mask(raw) == out


class Echo:
    async def stream(self, req):
        yield Delta(req.messages[0]["content"])


def client(ledger, *models, tenant="t", burst=100):
    app = create_app(Engine(list(models), ledger), {key_hash("k"): App(tenant)},
                     TokenBucket(1, burst))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t",
                             headers={"Authorization": "Bearer k"})


URL = "/v1/chat/completions"


async def test_http(ledger):
    async with client(ledger, M("a", Echo())) as c:
        body = {"messages": [{"role": "user", "content": "mail a@b.vn"}]}
        r = await c.post(URL, json=body)
        assert r.json()["choices"][0]["message"]["content"] == "mail [EMAIL]"
        assert (await c.post(URL, json=body, headers={"Authorization": "Bearer z"})
                ).status_code == 401
        assert (await c.post(URL, json={**body, "n": 2})).status_code == 400
        s = await c.post(URL, json={**body, "stream": True})
        assert s.text.endswith("data: [DONE]\n\n")
        r = await c.post(URL, json=body, headers={"X-Data-Class": "personal"})
        assert r.json()["error"]["code"] == "no_eligible_model"
    clean(ledger)


async def test_http_limits(ledger):
    async with client(ledger, M("a", Echo()), tenant="poor", burst=1) as c:
        assert (await c.post(URL, json={"messages": MSG})).status_code == 402
        assert (await c.post(URL, json={"messages": MSG})).status_code == 429


async def test_stream_error_has_no_done(ledger):
    async with client(ledger, M("a", Fake("x", DOWN))) as c:
        r = await c.post(URL, json={"messages": MSG, "stream": True})
        assert "stream_interrupted" in r.text and "[DONE]" not in r.text


@pytest.mark.parametrize("status,body,code", [
    (429, "", "rate_limited"), (401, "secret", "auth"), (200, "data: {bad\n\n", "bad_payload"),
    (200, 'data: {"choices":[{"delta":{"content":"x"}}]}\n\n', "truncated_stream"),
])
async def test_adapter_errors(status, body, code):
    tr = httpx.MockTransport(lambda r: httpx.Response(status, text=body))
    p = OpenAICompatible("http://x/v1", "m", client=httpx.AsyncClient(transport=tr))
    with pytest.raises(ProviderError, match=code):
        [c async for c in p.stream(ModelRequest(MSG, 5))]
