import asyncio

import pytest
from cryptography.exceptions import InvalidTag

from gateway.auth import App
from gateway.crypto import Box
from gateway.idempotency import Conflict, Idempotency
from gateway.providers import Fake
from tests.helpers import DOWN, MASTER, URL, M, body, clean, client, services, until


def build(ledger, *models, **kw):
    return services(ledger, *models, idem=Idempotency(ledger.db, Box(MASTER)), **kw)


H = {"Idempotency-Key": "k1"}


async def test_replay_charges_once(ledger):
    p = Fake("xin ", "chào")
    sv = build(ledger, M("a", p))
    async with client(sv) as c:
        a = await c.post(URL, json=body(), headers=H)
        spent = ledger.balance("spend:t")
        b = await c.post(URL, json=body(), headers=H)
        assert a.json()["choices"] == b.json()["choices"] and a.json()["usage"] == b.json()["usage"]
        # same key, same content except stream flag is a different body
        r = await c.post(URL, json=body("other"), headers=H)
        assert r.status_code == 409 and r.json()["error"]["code"] == "idempotency_body_mismatch"
    assert p.calls == 1 and ledger.balance("spend:t") == spent > 0
    clean(ledger)


async def test_stream_replay(ledger):
    p = Fake("a", "b")
    sv = build(ledger, M("a", p))
    async with client(sv) as c:
        for _ in range(2):
            r = await c.post(URL, json=body(stream=True), headers=H)
            assert r.text.endswith("[DONE]\n\n")
    assert p.calls == 1


async def test_concurrent_same_key(ledger):
    p = Fake(0.1, "x")
    sv = build(ledger, M("a", p))
    async with client(sv) as c:
        rs = await asyncio.gather(*(c.post(URL, json=body(), headers=H) for _ in range(8)))
    assert sorted(r.status_code for r in rs) == [200] + [409] * 7 and p.calls == 1


async def test_billed_failure_is_sticky_unbilled_is_released(ledger):
    p = Fake(DOWN)
    sv = build(ledger, M("a", p), engine_kw={"max_attempts": 1})
    async with client(sv) as c:
        for _ in range(2):
            assert (await c.post(URL, json=body(), headers=H)).status_code == 503
        assert p.calls == 1
        sv.engine.models[0].bulkhead.limit = 0  # rejected before any provider call
        assert (await c.post(URL, json=body(), headers={"Idempotency-Key": "k2"})).status_code == 503
        sv.engine.models[0].bulkhead.limit = 9
        sv.engine.models[0].provider = Fake("ok")
        assert (await c.post(URL, json=body(), headers={"Idempotency-Key": "k2"})).status_code == 200


async def test_scope_is_per_tenant_and_content_is_encrypted(ledger):
    sv = build(ledger, M("a", Fake("bí mật riêng")))
    async with client(sv) as c:
        await c.post(URL, json=body("câu hỏi riêng"), headers=H)
    await sv.drain()
    with ledger.tx() as db:
        blob = db.execute("SELECT result FROM idem").fetchone()[0]
        dump = "\n".join(db.iterdump())
    assert "bí mật" not in dump and "câu hỏi riêng" not in dump and "k1" not in dump
    i = sv.idem
    other = await i.begin("t2", "", "k1", b"x", 5)
    assert other.replay is None
    with pytest.raises(InvalidTag):
        i.box.open("t2", other.scope, blob)


async def test_expiry_and_crash_outcome(ledger):
    now = [1000.0]
    i = Idempotency(ledger.db, Box(MASTER), clock=lambda: now[0])
    await i.begin("t", "a", "k", b"x", 5)
    with pytest.raises(Conflict, match="in_progress"):
        await i.begin("t", "a", "k", b"x", 5)
    now[0] += 6  # owner died: we cannot know whether the provider billed
    with pytest.raises(Conflict, match="outcome_unknown"):
        await i.begin("t", "a", "k", b"x", 5)
    now[0] += 24 * 3600
    assert await i.begin("t", "a", "k", b"x", 5)


async def test_cancelled_request_does_not_leave_key_in_progress(ledger):
    sv = build(ledger, M("a", Fake("x", 30.0)))
    async with client(sv) as c:
        t = asyncio.create_task(c.post(URL, json=body(), headers=H))
        await until(lambda: sv.engine.inflight == 1)
        t.cancel()
        await asyncio.wait([t])
        await until(lambda: not sv.tasks)
        r = await c.post(URL, json=body(), headers=H)
        assert r.status_code == 409 and r.json()["error"]["code"] == "client_cancelled"
    clean(ledger)


async def test_key_without_support_is_refused(ledger):
    async with client(services(ledger, M("a", Fake("x")), app=App("t"))) as c:
        assert (await c.post(URL, json=body(), headers=H)).status_code == 400
