"""Policy: JSON data only (no code), statically checked, HMAC-signed, versioned, four-eyes.

States: draft -> evaluated (gate passed) -> approved -> active; rollback re-activates an earlier
version that was active before. The data plane only loads a snapshot whose signature verifies."""

import hashlib
import hmac
import json
import time

from gateway.router import FEATURES

TOP = {"default", "classes", "constraints", "fallback", "rollout", "router"}
CLASS = {"min_quality", "max_p95_ms", "allow", "cascade"}


class PolicyError(ValueError):
    pass


def canonical(body: dict) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def check(body: dict, models: dict) -> list[str]:
    """models: name -> {"local": bool, "priced": bool}. Returns problems; empty means valid."""
    p: list[str] = []
    if not isinstance(body, dict) or set(body) - TOP:
        return ["unknown top-level key"]
    if body.get("default") not in models:
        p.append("default model does not exist")
    elif not models[body["default"]]["priced"]:
        p.append("default model has no price")
    for name, c in (body.get("classes") or {}).items():
        if not isinstance(c, dict) or set(c) - CLASS:
            p.append(f"class {name}: unknown key")
            continue
        allow = c.get("allow", list(models))
        bad = [m for m in allow if m not in models]
        if bad:
            p.append(f"class {name}: unknown model {bad}")
        if not any(models.get(m, {}).get("priced") for m in allow):
            p.append(f"class {name}: no priced model")
        q = c.get("min_quality", 0)
        if not isinstance(q, (int, float)) or not 0 <= q <= 1:
            p.append(f"class {name}: min_quality out of range")
    for name, c in (body.get("constraints") or {}).items():
        if set(c) - {"allow_tags"} or c.get("allow_tags") not in (["local"], []):
            p.append(f"constraint {name}: only allow_tags [local] is supported")
        elif c["allow_tags"] == ["local"] and not any(v["local"] for v in models.values()):
            p.append(f"constraint {name}: no local model can satisfy it")
    fb = body.get("fallback") or {}
    if set(fb) - {"on", "max_attempts"} or not 1 <= fb.get("max_attempts", 2) <= 5:
        p.append("fallback: max_attempts must be 1..5")
    st = (body.get("rollout") or {}).get("stages", [100])
    if not st or st != sorted(set(st)) or st[-1] != 100 or st[0] <= 0:
        p.append("rollout: stages must increase and end at 100")
    r = body.get("router") or {"kind": "cheapest"}
    if r.get("kind") not in ("cheapest", "rules", "logistic"):
        p.append("router: unknown kind")
    elif r["kind"] == "logistic":
        w = r.get("weights") or {}
        if set(w) - {*FEATURES, "bias"} or not all(isinstance(v, (int, float)) for v in
                                                   w.values()):
            p.append("router: unknown or non-numeric weight")
        if not 0 < r.get("threshold", -1) < 1:
            p.append("router: threshold must be in (0, 1)")
    elif r["kind"] == "rules":
        for x in r.get("rules") or []:
            if x.get("feature") not in FEATURES or x.get("op") not in (">=", "<=") \
                    or not isinstance(x.get("value"), (int, float)):
                p.append("router: bad rule")
    return p


def sign(key: bytes, version: int, body: dict) -> str:
    return hmac.new(key, str(version).encode() + b"|" + canonical(body), hashlib.sha256).hexdigest()


SCHEMA = """  # created with the rest in gateway/db.py
CREATE TABLE IF NOT EXISTS policy(version INTEGER PRIMARY KEY, body TEXT NOT NULL,
  author TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL, gate TEXT, signature TEXT,
  approver TEXT, activated REAL);
CREATE TABLE IF NOT EXISTS policy_event(id INTEGER PRIMARY KEY, version INT, actor TEXT,
  action TEXT, reason TEXT, at REAL);
"""


class Store:
    """All checks of who may do what live here, on the server, with the server-side key id."""

    def __init__(self, db, key: bytes, models: dict):
        self.db, self.key, self.models = db, key, models

    def _log(self, c, v, actor, action, reason=""):
        c.execute("INSERT INTO policy_event(version,actor,action,reason,at) VALUES (?,?,?,?,?)",
                  (v, actor, action, reason, time.time()))

    def create(self, body: dict, author: str) -> int:
        problems = check(body, self.models)
        if problems:
            raise PolicyError("; ".join(problems))

        def op(c):
            v = c.execute("INSERT INTO policy(body,author,state,created) VALUES (?,?,?,?)",
                          (json.dumps(body), author, "draft", time.time())).lastrowid
            self._log(c, v, author, "create")
            return v
        return self.db.call(op)

    def get(self, v: int) -> dict:
        row = self.db.call(lambda c: c.execute(
            "SELECT version,body,author,state,gate,approver,signature FROM policy WHERE version=?",
            (v,)).fetchone())
        if row is None:
            raise KeyError(v)
        return {"version": row[0], "body": json.loads(row[1]), "author": row[2],
                "state": row[3], "gate": json.loads(row[4]) if row[4] else None,
                "approver": row[5], "signed": bool(row[6])}

    def evaluate(self, v: int, gate, actor: str) -> dict:
        """gate(body) -> {"pass": bool, ...}. Only drafts and failed evaluations re-run."""
        p = self.get(v)
        if p["state"] not in ("draft", "rejected"):
            raise PolicyError("only a draft can be evaluated")
        res = gate(p["body"])

        def op(c):
            c.execute("UPDATE policy SET state=?, gate=? WHERE version=?",
                      ("evaluated" if res["pass"] else "rejected", json.dumps(res), v))
            self._log(c, v, actor, "evaluate", "pass" if res["pass"] else "fail")
        self.db.call(op)
        return res

    def approve(self, v: int, approver: str) -> None:
        def op(c):
            row = c.execute("SELECT author,state,body FROM policy WHERE version=?",
                            (v,)).fetchone()
            if row is None:
                raise KeyError(v)
            if row[1] != "evaluated":
                raise PolicyError("policy has not passed the gate")
            if row[0] == approver:
                raise PolicyError("four eyes: the author cannot approve")
            c.execute("UPDATE policy SET state='approved', approver=?, signature=? WHERE "
                      "version=?", (approver, sign(self.key, v, json.loads(row[2])), v))
            self._log(c, v, approver, "approve")
        self.db.call(op)

    def activate(self, v: int, actor: str, reason: str = "") -> None:
        def op(c):
            row = c.execute("SELECT state FROM policy WHERE version=?", (v,)).fetchone()
            if row is None:
                raise KeyError(v)
            if row[0] not in ("approved", "retired"):
                raise PolicyError("only an approved policy can be activated")
            c.execute("UPDATE policy SET state='retired' WHERE state='active'")
            c.execute("UPDATE policy SET state='active', activated=? WHERE version=?",
                      (time.time(), v))
            self._log(c, v, actor, "activate", reason)
        self.db.call(op)

    def rollback(self, actor: str, reason: str) -> int:
        if not reason.strip():
            raise PolicyError("reason required")
        row = self.db.call(lambda c: c.execute(
            "SELECT version FROM policy WHERE state='retired' AND signature IS NOT NULL "
            "ORDER BY activated DESC LIMIT 1").fetchone())
        if row is None:
            raise PolicyError("nothing to roll back to")
        self.activate(row[0], actor, "rollback: " + reason)
        return row[0]

    def active(self) -> tuple[int, dict] | None:
        """Verified snapshot or None. A bad signature is never loaded."""
        row = self.db.call(lambda c: c.execute(
            "SELECT version, body, signature FROM policy WHERE state='active'").fetchone())
        if row is None:
            return None
        body = json.loads(row[1])
        if not row[2] or not hmac.compare_digest(row[2], sign(self.key, row[0], body)):
            raise PolicyError("signature mismatch")
        return row[0], body
