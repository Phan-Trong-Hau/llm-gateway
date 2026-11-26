import json
import time

import httpx
import pytest

from gateway import admin
from gateway.app import create_app
from gateway.auth import KeyStore
from gateway.policy import PolicyError, Store, check, sign
from gateway.policy.runtime import Active
from gateway.providers import Fake
from tests.helpers import URL, M, body, clean, services

MODELS = {"cheap": {"local": True, "priced": True}, "strong": {"local": False, "priced": True},
          "free": {"local": False, "priced": False}}
GOOD = {"default": "cheap", "classes": {"simple": {"min_quality": 0.5},
                                        "critical": {"allow": ["strong"]}},
        "constraints": {"personal": {"allow_tags": ["local"]}},
        "fallback": {"on": ["unavailable"], "max_attempts": 2},
        "rollout": {"stages": [1, 5, 25, 100]},
        "router": {"kind": "logistic", "weights": {"bias": -1, "n_digits": 2},
                   "threshold": 0.5}}


@pytest.mark.parametrize("bad", [
    {**GOOD, "default": "nope"}, {**GOOD, "default": "free"}, {**GOOD, "exec": "rm -rf"},
    {**GOOD, "classes": {"x": {"allow": ["ghost"]}}},
    {**GOOD, "classes": {"x": {"allow": ["free"]}}},
    {**GOOD, "classes": {"x": {"min_quality": 3}}},
    {**GOOD, "rollout": {"stages": [5, 1, 100]}}, {**GOOD, "rollout": {"stages": [1, 50]}},
    {**GOOD, "fallback": {"max_attempts": 9}},
    {**GOOD, "router": {"kind": "python", "code": "import os"}},
    {**GOOD, "router": {"kind": "logistic", "weights": {"__import__": 1}, "threshold": 0.5}},
    {**GOOD, "router": {"kind": "logistic", "weights": {}, "threshold": 1.5}},
    {**GOOD, "constraints": {"personal": {"allow_tags": ["gpu"]}}},
])
def test_static_check_rejects(bad):
    assert check(bad, MODELS)


def test_static_check_accepts_good():
    assert check(GOOD, MODELS) == []
    assert check({"default": "cheap", "constraints": {"personal": {"allow_tags": ["local"]}}},
                 {"cheap": {"local": False, "priced": True}})  # nothing local to satisfy it


def gate_ok(body):
    return {"pass": True}


def test_lifecycle_four_eyes_and_signature(ledger):
    s = Store(ledger.db, b"k" * 32, MODELS)
    v = s.create(GOOD, "alice")
    with pytest.raises(PolicyError):
        s.approve(v, "bob")  # gate first
    s.evaluate(v, gate_ok, "alice")
    with pytest.raises(PolicyError, match="four eyes"):
        s.approve(v, "alice")
    s.approve(v, "bob")
    s.activate(v, "bob")
    assert s.active() == (v, GOOD)
    with ledger.tx() as db:  # tampering with the stored body
        db.execute("UPDATE policy SET body=? WHERE version=?",
                   (json.dumps({**GOOD, "default": "strong"}), v))
    with pytest.raises(PolicyError, match="signature"):
        s.active()
    a = Active(s, {"default": "x"})
    a.refresh()
    assert a.body == {"default": "x"} and a.errors == 1  # keeps the last good snapshot


def test_failed_gate_cannot_be_approved_and_rollback_needs_reason(ledger):
    s = Store(ledger.db, b"k" * 32, MODELS)
    v1 = s.create(GOOD, "a")
    s.evaluate(v1, gate_ok, "a")
    s.approve(v1, "b")
    s.activate(v1, "b")
    v2 = s.create({**GOOD, "default": "strong"}, "a")
    assert not s.evaluate(v2, lambda b: {"pass": False}, "a")["pass"]
    with pytest.raises(PolicyError):
        s.approve(v2, "b")
    with pytest.raises(PolicyError):
        s.rollback("b", " ")
    v3 = s.create({**GOOD, "default": "strong"}, "a")
    s.evaluate(v3, gate_ok, "a")
    s.approve(v3, "b")
    s.activate(v3, "b")
    t = time.monotonic()
    assert s.rollback("b", "canary error rate") == v1
    assert time.monotonic() - t < 1 and s.active()[0] == v1
    assert sign(b"k" * 32, v1, GOOD) != sign(b"j" * 32, v1, GOOD)


@pytest.fixture
def env(ledger):
    ks = KeyStore(ledger.db)
    for t in ("platform", "t", "u"):
        ks.add_tenant(t)
    ks.add_app("p", "platform")
    ks.add_app("a", "t", rate=1000, burst=1000)
    ks.add_app("b", "u")
    keys = {r: ks.issue("p", r)[1] for r in ("developer", "ai_engineer", "admin", "finance",
                                              "security")}
    keys["admin2"] = ks.issue("p", "admin")[1]
    keys["dev_t"] = ks.issue("a")[1]
    keys["dev_u"] = ks.issue("b")[1]
    ledger.fund("x", "u", 10)
    cheap, strong = M("cheap", Fake("c"), q=0.7, price=1_000_000, local=True), \
        M("strong", Fake("s"), q=0.9, price=3_000_000)
    from gateway.events import Outbox
    sv = services(ledger, cheap, strong, keys=ks, outbox=Outbox(ledger.db))
    sv.policies = Store(ledger.db, b"k" * 32, MODELS | {"cheap": {"local": True,
                                                                   "priced": True}})
    sv.engine.policy = Active(sv.policies, {"default": "cheap"})
    sv.gate = gate_ok
    api = create_app(sv.engine, services=sv, admin=admin.install)
    c = httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://t")
    yield c, keys, sv
    clean(ledger)


def H(k):
    return {"Authorization": f"Bearer {k}"}


# SPEC matrix: create, approve (others'), read
ROLES = [("developer", 403, 403, 403), ("ai_engineer", 200, 200, 200), ("admin", 200, 200, 200),
         ("finance", 403, 403, 403), ("security", 403, 403, 200)]


@pytest.mark.parametrize("role,create,approve,read", ROLES)
async def test_role_matrix_for_policies(env, role, create, approve, read):
    c, k, _ = env
    r = await c.post("/admin/v1/policies", json={"body": GOOD}, headers=H(k[role]))
    assert r.status_code == create
    v = (await c.post("/admin/v1/policies", json={"body": GOOD}, headers=H(k["admin2"]))
         ).json()["version"]
    assert (await c.post(f"/admin/v1/policies/{v}/evaluate", headers=H(k["admin2"]))
            ).status_code == 202
    assert (await c.post(f"/admin/v1/policies/{v}/approve", headers=H(k[role]))
            ).status_code == approve
    assert (await c.get(f"/admin/v1/policies/{v}", headers=H(k[role]))).status_code == read


async def test_four_eyes_ignores_client_headers(env):
    c, k, _ = env
    v = (await c.post("/admin/v1/policies", json={"body": GOOD}, headers=H(k["admin"]))
         ).json()["version"]
    await c.post(f"/admin/v1/policies/{v}/evaluate", headers=H(k["admin"]))
    r = await c.post(f"/admin/v1/policies/{v}/approve",
                     headers={**H(k["admin"]), "X-User": "someone-else", "X-Actor": "bob"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "policy_rejected"
    assert (await c.post(f"/admin/v1/policies/{v}/approve", headers=H(k["admin2"]))
            ).status_code == 200


async def test_bad_policy_text_is_ours_not_an_exception(env):
    c, k, _ = env
    r = await c.post("/admin/v1/policies", json={"body": {"default": "x", "evil": "<script>"}},
                     headers=H(k["admin"]))
    assert r.status_code == 409 and "<script>" not in r.text + str(r.headers)
    assert (await c.post("/admin/v1/policies/999/evaluate", headers=H(k["admin"]))
            ).status_code == 404


async def test_routing_follows_the_active_policy_and_explain(env):
    c, k, sv = env
    r = await c.post(URL, json=body("1234 5678 9012 3456 hard"), headers=H(k["dev_t"]))
    assert r.json()["model"] == "cheap"
    v = (await c.post("/admin/v1/policies", json={"body": GOOD}, headers=H(k["admin"]))
         ).json()["version"]
    await c.post(f"/admin/v1/policies/{v}/evaluate", headers=H(k["admin"]))
    await c.post(f"/admin/v1/policies/{v}/approve", headers=H(k["admin2"]))
    r = await c.post(URL, json=body("1234 5678 9012 3456 hard"), headers=H(k["dev_t"]))
    rid = r.headers["x-request-id"]
    assert r.json()["model"] == "strong"
    assert (await c.post(URL, json=body("hi"), headers=H(k["dev_t"]))).json()["model"] == "cheap"
    r = await c.post(URL, json=body("1234 5678"), headers={**H(k["dev_t"]),
                                                          "X-Task-Class": "personal"})
    await sv.drain()
    ex = (await c.get(f"/admin/v1/requests/{r.headers['x-request-id']}/explain",
                      headers=H(k["admin"]))).json()
    assert r.json()["model"] == "cheap", ex  # local only
    r = await c.post(URL, json=body("hi"), headers={**H(k["dev_t"]), "X-Task-Class": "critical"})
    assert r.json()["model"] == "strong"
    assert (await c.post(URL, json=body("hi"), headers={**H(k["dev_t"]),
                                                       "X-Task-Class": "nope"})).status_code == 400
    await sv.drain()
    e = (await c.get(f"/admin/v1/requests/{rid}/explain", headers=H(k["dev_t"]))).json()
    assert e["explain"]["policy_version"] == v and e["explain"]["router"]["hard"]
    assert [x["model"] for x in e["explain"]["candidates"]] == ["cheap", "strong"]
    # another tenant cannot tell whether it exists
    assert (await c.get(f"/admin/v1/requests/{rid}/explain", headers=H(k["dev_u"]))
            ).status_code == 404
    assert (await c.get(f"/admin/v1/requests/{rid}/explain", headers=H(k["security"]))
            ).status_code == 200
    r = await c.post("/admin/v1/policies/rollback", json={"reason": "test"},
                     headers=H(k["admin"]))
    assert r.status_code == 409  # nothing earlier was active


async def test_explain_lists_why_each_model_was_dropped(env):
    c, k, sv = env
    r = await c.post(URL, json=body("x", tools=[{"type": "function", "function": {"name": "f"}}]),
                     headers={**H(k["dev_t"]), "X-Data-Class": "personal"})
    rid = r.headers["x-request-id"]
    await sv.drain()
    e = (await c.get(f"/admin/v1/requests/{rid}/explain", headers=H(k["admin"]))).json()
    assert "explain" in e, (e, r.text)
    assert {x["model"]: x["reason"] for x in e["explain"]["rejected"]} == {"strong": "local_only"}


async def test_ui_has_a_strict_policy_and_no_inline_script(env):
    c, k, _ = env
    r = await c.get("/ui")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert "<script>" not in r.text and "innerHTML" not in (await c.get("/ui/app.js")).text
    r = await c.get("/admin/v1/policies", headers=H(k["finance"]))
    assert r.status_code == 403  # the page cannot widen anything: checks are on the server
    assert (await c.get("/admin/v1/policies", headers=H(k["security"]))).status_code == 200
