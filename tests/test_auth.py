import time

import httpx
import pytest

from gateway import admin
from gateway.app import create_app
from gateway.auth import KeyStore
from gateway.db import Unavailable
from gateway.providers import Fake
from tests.helpers import URL, M, body, client, services


@pytest.fixture
def ks(ledger):
    k = KeyStore(ledger.db)
    k.add_tenant("t")
    k.add_tenant("other")
    k.add_tenant("platform")
    k.add_app("a", "t", rate=1000, burst=1000)
    k.add_app("b", "other")
    k.add_app("p", "platform")
    return k


async def test_secret_is_never_stored(ks, ledger):
    kid, key = ks.issue("a")
    assert (await ks.lookup(key)).tenant == "t"
    with ledger.tx() as db:
        dump = "\n".join(db.iterdump())
    assert key not in dump and key[12:] not in dump and key[:12] in dump
    raw = open(ledger.path, "rb").read() + open(ledger.path + "-wal", "rb").read()
    assert key[12:].encode() not in raw


async def test_revoke_is_immediate_here_and_bounded_elsewhere(ks, ledger):
    now = [0.0]
    other = KeyStore(ledger.db, clock=lambda: now[0])  # a second replica's cache
    kid, key = ks.issue("a")
    assert await ks.lookup(key) and await other.lookup(key)
    assert ks.revoke(kid) and not ks.revoke(kid)
    assert await ks.lookup(key) is None
    now[0] = 4.9
    assert await other.lookup(key) is None


async def test_expiry_even_when_cached(ks):
    _, key = ks.issue("a", expires=time.time() + 0.15)
    assert await ks.lookup(key)
    time.sleep(0.2)
    assert await ks.lookup(key) is None


async def test_rotation(ks):
    kid, old = ks.issue("a", "ai_engineer")
    _, new = ks.rotate(kid, overlap_s=0.15)
    assert await ks.lookup(old) and (await ks.lookup(new)).role == "ai_engineer"
    time.sleep(0.2)
    assert await ks.lookup(old) is None and await ks.lookup(new)
    with pytest.raises(KeyError):
        ks.rotate("nope")


async def test_disabled_tenant(ks, ledger):
    _, key = ks.issue("a")
    with ledger.tx() as db:
        db.execute("UPDATE tenant SET disabled=1 WHERE id='t'")
    assert await ks.lookup(key) is None


def test_bad_config_refused(ks):
    for c in ({"rate": 0}, {"x": 1}, {"tpm": True}, {"priority": 9}, {"local_only": "no"},
              {"weight": 1e-9}):
        with pytest.raises(ValueError):
            ks.add_app("c", "t", **c)


async def test_auth_store_down_fails_closed(ks, ledger):
    _, key = ks.issue("a")
    ledger.db.close()
    with pytest.raises(Unavailable):
        await ks.lookup(key)


ROLE_MATRIX = [("developer", 200, 403), ("ai_engineer", 200, 403), ("admin", 403, 200),
               ("finance", 403, 403), ("security", 403, 403)]


@pytest.mark.parametrize("role,call,mint", ROLE_MATRIX)
async def test_role_matrix(ks, ledger, role, call, mint):
    sv = services(ledger, M("m", Fake("x")), keys=ks)
    api = create_app(sv.engine, services=sv, admin=admin.install)
    _, app_key = ks.issue("a", role)
    _, plat_key = ks.issue("p", role)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://t") as c:
        h = {"Authorization": f"Bearer {app_key}"}
        assert (await c.post(URL, json=body(), headers=h)).status_code == call
        # a tenant's own admin cannot mint keys, whatever the role
        assert (await c.post("/admin/v1/keys", json={"app": "b"}, headers=h)).status_code == 403
        h = {"Authorization": f"Bearer {plat_key}"}
        assert (await c.post("/admin/v1/keys", json={"app": "b"}, headers=h)).status_code == mint


async def test_admin_flow_and_audit(ks, ledger):
    sv = services(ledger, M("m", Fake("x")), keys=ks)
    api = create_app(sv.engine, services=sv, admin=admin.install)
    _, adm = ks.issue("p", "admin")
    _, dev = ks.issue("a")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://t",
                                 headers={"Authorization": f"Bearer {adm}"}) as c:
        assert (await c.post("/admin/v1/tenants", json={"id": "n"})).status_code == 200
        assert (await c.post("/admin/v1/tenants", json={"id": "n"})).status_code == 409
        f = {"tenant": "n", "amount_micros": 5, "reference": "r"}
        assert (await c.post("/admin/v1/budgets", json=f)).json() == {"available_micros": 5}
        assert (await c.post("/admin/v1/budgets", json=f)).status_code == 409  # no double fund
        r = await c.post("/admin/v1/keys", json={"app": "zzz"})
        assert r.status_code == 409 and "zzz" not in r.text
        h = {"Authorization": f"Bearer {dev}"}
        assert (await c.get("/admin/v1/budgets/t", headers=h)).status_code == 200
        assert (await c.get("/admin/v1/budgets/other", headers=h)).status_code == 403
        bad = await c.post("/admin/v1/budgets", json={"tenant": "SECRET<x>"})
        assert bad.status_code == 400 and "SECRET" not in bad.text
    with ledger.tx() as db:
        acts = [r[0] for r in db.execute("SELECT body FROM outbox WHERE kind='audit'")]
    assert any("budget.fund" in a for a in acts) and all(adm not in a for a in acts)


async def test_models_list_only_allowed(ledger):
    from gateway.auth import App
    sv = services(ledger, M("m1", Fake("x")), M("m2", Fake("x")), app=App("t", models=["m1"]))
    async with client(sv) as c:
        ids = [m["id"] for m in (await c.get("/v1/models")).json()["data"]]
        assert "m1" in ids and "m2" not in ids
        assert (await c.post(URL, json=body(model="m1"))).json()["model"] == "m1"
        r = await c.post(URL, json=body(model="m2"))
        assert r.status_code == 400 and r.json()["error"]["code"] == "model_not_allowed"
