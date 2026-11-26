"""Control-plane endpoints. Only keys of the `platform` tenant may act across tenants."""

import contextlib
import sqlite3
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from gateway.app import Services, Strict, err
from gateway.db import Unavailable
from gateway.events import emit
from gateway.policy import PolicyError
from gateway.types import GatewayError

PLATFORM = "platform"
NAME = r"^[a-z0-9][a-z0-9-]{0,62}$"


class NewTenant(Strict):
    id: str = Field(pattern=NAME)


class NewApp(Strict):
    id: str = Field(pattern=NAME)
    tenant: str = Field(pattern=NAME)
    config: dict = Field(default_factory=dict)


class NewKey(Strict):
    app: str
    role: str = "developer"
    expires: float | None = None


class Rotate(Strict):
    overlap_s: float = Field(0, ge=0, le=7 * 86400)


class Fund(Strict):
    tenant: str = Field(pattern=NAME)
    amount_micros: int = Field(gt=0, le=10**15)
    reference: str = Field(min_length=1, max_length=100)


class NewPrice(Strict):
    model: str
    input: int = Field(ge=0)
    output: int = Field(ge=0)
    cached: int = Field(ge=0)
    valid_from: float
    source_url: str = Field(max_length=500)


class NewPolicy(Strict):
    body: dict


class Rollback(Strict):
    reason: str = Field(min_length=3, max_length=500)


class Erase(Strict):
    tenant: str
    subject: str | None = None


def _ascii(s: str) -> str:
    """Our own static-check messages only (never exception text from elsewhere)."""
    return s.encode("ascii", "replace").decode()[:300]


def install(api: FastAPI, sv: Services, identify) -> None:
    ks, ledger = sv.keys, sv.engine.ledger

    async def guard(request: Request, perm: str, tenant: str | None = None):
        who = await identify(request)
        if not who.can(perm) or (who.tenant != PLATFORM and
                                 not (perm == "budget:read" and who.tenant == tenant)):
            raise GatewayError(403, "forbidden")
        return who

    async def act(request, perm, fn, tenant=None):
        try:
            who = await guard(request, perm, tenant)
            return await run_in_threadpool(fn, who)
        except GatewayError as e:
            return err(e.status, e.code, e.retry_after)
        except PolicyError as e:  # our own static-check text, ASCII only
            return err(409, "policy_rejected", headers={"X-Reason": _ascii(str(e))})
        except Unavailable:
            return err(503, "ledger_unavailable", 1)
        except sqlite3.IntegrityError:
            return err(409, "conflict")
        except (ValueError, TypeError):
            return err(400, "invalid_request")
        except KeyError:
            return err(404, "not_found")

    def audit(who, action, **detail):
        ledger.db.call(lambda db: emit(db, f"audit:{uuid.uuid4().hex}", "audit", {
            "actor": who.key_id, "action": action, **detail, "at": time.time()}), critical=True)

    @api.post("/admin/v1/tenants")
    async def tenant(request: Request, b: NewTenant):
        def go(who):
            ks.add_tenant(b.id)
            audit(who, "tenant.create", tenant=b.id)
            return {"id": b.id}
        return await act(request, "tenants", go)

    @api.post("/admin/v1/apps")
    async def app(request: Request, b: NewApp):
        def go(who):
            ks.add_app(b.id, b.tenant, **b.config)
            audit(who, "app.create", app=b.id, tenant=b.tenant)
            return {"id": b.id}
        return await act(request, "tenants", go)

    @api.post("/admin/v1/keys")
    async def key(request: Request, b: NewKey):
        def go(who):
            kid, secret = ks.issue(b.app, b.role, b.expires, who.key_id)
            return {"id": kid, "key": secret}  # shown once
        return await act(request, "keys", go)

    @api.post("/admin/v1/keys/{kid}/rotate")
    async def rotate(request: Request, kid: str, b: Rotate):
        def go(who):
            new, secret = ks.rotate(kid, b.overlap_s, who.key_id)
            return {"id": new, "key": secret}
        return await act(request, "keys", go)

    @api.post("/admin/v1/keys/{kid}/revoke")
    async def revoke(request: Request, kid: str):
        return await act(request, "keys", lambda who: {"revoked": ks.revoke(kid, who.key_id)})

    @api.post("/admin/v1/budgets")
    async def fund(request: Request, b: Fund):
        def go(who):
            ledger.fund(b.reference, b.tenant, b.amount_micros)
            audit(who, "budget.fund", tenant=b.tenant, amount=b.amount_micros)
            return {"available_micros": ledger.balance(f"avail:{b.tenant}")}
        return await act(request, "budget:write", go)

    @api.get("/admin/v1/budgets/{tenant}")
    async def budget(request: Request, tenant: str):
        return await act(request, "budget:read", lambda _: {
            f"{k}_micros": ledger.balance(f"{k}:{tenant}") for k in ("avail", "held", "spend")},
            tenant)

    @api.get("/admin/v1/reconcile")
    async def reconcile(request: Request):
        return await act(request, "budget:write", lambda _: ledger.reconcile())

    @api.post("/admin/v1/prices")
    async def price(request: Request, b: NewPrice):
        def go(who):
            if sv.engine.book is None:
                raise ValueError
            pid = sv.engine.book.add(b.model, b.input, b.output, b.cached, b.valid_from,
                                     b.source_url)
            audit(who, "price.add", model=b.model, price=pid)
            return {"id": pid}
        return await act(request, "price:write", go)

    def pstore():
        if getattr(sv, "policies", None) is None:
            raise GatewayError(404, "policies_disabled")
        return sv.policies

    pact = act

    @api.post("/admin/v1/policies")
    async def policy_create(request: Request, b: NewPolicy):
        return await pact(request, "policy:write",
                          lambda who: {"version": pstore().create(b.body, who.key_id)})

    @api.get("/admin/v1/policies")
    async def policy_list(request: Request):
        try:
            try:
                await guard(request, "policy:read")
            except GatewayError:
                await guard(request, "policy:write")
        except GatewayError as e:
            return err(e.status, e.code)
        rows = await run_in_threadpool(lambda: ledger.db.call(lambda c: c.execute(
            "SELECT version,state,author,approver FROM policy ORDER BY version DESC LIMIT 200"
        ).fetchall()))
        return {"policies": [dict(zip(("version", "state", "author", "approver"), r,
                                      strict=True)) for r in rows]}

    ui = Path(__file__).parents[1] / "ui"
    csp = {"Content-Security-Policy": "default-src 'none'; script-src 'self'; "
           "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
           "base-uri 'none'; form-action 'none'", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}

    @api.get("/ui")
    async def ui_page():
        return FileResponse(ui / "index.html", media_type="text/html", headers=csp)

    @api.get("/ui/app.js")
    async def ui_js():
        return FileResponse(ui / "app.js", media_type="text/javascript", headers=csp)

    @api.get("/admin/v1/policies/{v}")
    async def policy_get(request: Request, v: int):
        try:
            who = await guard(request, "policy:read")
        except GatewayError:
            try:
                who = await guard(request, "policy:write")
            except GatewayError as e:
                return err(e.status, e.code)
        del who
        try:
            return await run_in_threadpool(pstore().get, v)
        except KeyError:
            return err(404, "not_found")
        except GatewayError as e:
            return err(e.status, e.code)

    @api.post("/admin/v1/policies/{v}/evaluate", status_code=202)
    async def policy_eval(request: Request, v: int):
        from fastapi.responses import JSONResponse
        r = await pact(request, "policy:write",
                       lambda who: pstore().evaluate(v, sv.gate, who.key_id))
        return JSONResponse(r, status_code=202) if isinstance(r, dict) else r

    @api.post("/admin/v1/policies/{v}/approve")
    async def policy_approve(request: Request, v: int):
        def go(who):
            pstore().approve(v, who.key_id)  # four eyes checked in the store, by key id
            pstore().activate(v, who.key_id, "approved")
            sv.engine.policy.refresh()
            return {"active": v}
        return await pact(request, "policy:approve", go)

    @api.post("/admin/v1/policies/rollback")
    async def policy_rollback(request: Request, b: Rollback):
        def go(who):
            t = time.monotonic()
            v = pstore().rollback(who.key_id, b.reason)
            sv.engine.policy.refresh()
            return {"active": v, "seconds": round(time.monotonic() - t, 4)}
        return await pact(request, "policy:approve", go)

    @api.get("/admin/v1/requests/{rid}/explain")
    async def explain(request: Request, rid: str):
        try:
            who = await identify(request)
        except GatewayError as e:
            return err(e.status, e.code)
        ev = await run_in_threadpool(find_request, rid)
        # unknown and someone else's request look the same: no existence oracle
        if ev is None or not (who.tenant == PLATFORM and who.can("audit:read") or
                              who.tenant == PLATFORM and who.can("policy:write") or
                              who.tenant == ev["tenant"] and who.can("budget:read")):
            return err(404, "not_found")
        return {k: ev.get(k) for k in ("request_id", "status", "model", "route", "explain",
                                        "cost_micros", "outcome")}

    def find_request(rid: str):
        import json
        import sqlite3
        q = "SELECT body FROM {} WHERE kind='request' AND json_extract(body,'$.request_id')=?"
        row = ledger.db.call(lambda c: c.execute(q.format("outbox"), (rid,)).fetchone())
        if row is None and getattr(sv, "events_path", None):
            with contextlib.closing(sqlite3.connect(sv.events_path)) as c:
                try:
                    row = c.execute(q.format("event"), (rid,)).fetchone()
                except sqlite3.OperationalError:
                    row = None
        return json.loads(row[0]) if row else None

    @api.post("/admin/v1/cache/erase")
    async def erase(request: Request, b: Erase):
        try:
            who = await guard(request, "cache:erase")
        except GatewayError as e:
            return err(e.status, e.code)
        n = await sv.cache.erase(b.tenant, b.subject) if sv.cache else 0
        if n is None:
            return err(503, "cache_unreachable_not_erased", 5)
        await run_in_threadpool(audit, who, "cache.erase", tenant=b.tenant)
        return {"deleted": n}
