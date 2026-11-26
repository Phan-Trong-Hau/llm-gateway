"""Virtual keys: only a hash and a short prefix are stored; the secret is shown once."""

import hashlib
import json
import secrets
import sqlite3
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, field

from gateway.db import Database
from gateway.events import emit

ROLES = {
    "developer": {"call", "budget:read"},
    "ai_engineer": {"call", "budget:read", "policy:write", "policy:approve"},  # not own
    "admin": {"keys", "tenants", "budget:read", "budget:write", "price:write", "policy:write",
              "policy:approve", "audit:read", "cache:erase"},
    "finance": {"budget:read", "budget:write"},
    "security": {"audit:read", "policy:read", "cache:erase"},
}
CACHE_TTL = 2.0  # other processes notice a revocation within this; the acceptance is 5 s


@dataclass
class App:
    tenant: str
    local_only: bool = False
    id: str = ""
    role: str = "developer"
    key_id: str = ""
    models: list[str] = field(default_factory=list)  # empty = virtual models only
    rate: float = 50.0
    burst: float = 100.0
    tpm: int = 1_000_000  # token quota per minute
    weight: float = 1.0
    priority: int = 0
    cache: bool = False
    pii_restore: bool = False
    expires: float | None = None
    deny_output: list[str] = field(default_factory=list)

    def can(self, perm: str) -> bool:
        return perm in ROLES.get(self.role, set())


CONFIG = {"local_only", "models", "rate", "burst", "tpm", "weight", "priority", "cache",
          "pii_restore", "deny_output"}


def validate_config(c: dict) -> dict:
    if set(c) - CONFIG:
        raise ValueError("unknown config field")
    d = App("x", **c)
    for k, t in (("local_only", bool), ("cache", bool), ("pii_restore", bool), ("tpm", int),
                 ("priority", int)):
        if type(getattr(d, k)) is not t:
            raise ValueError(f"bad {k}")
    for k in ("rate", "burst", "weight"):
        v = getattr(d, k)
        if type(v) not in (int, float) or not 0 < v <= 1e6:
            raise ValueError(f"bad {k}")
    if not 0.1 <= d.weight <= 100:
        raise ValueError("bad weight")
    if d.priority not in (0, 1) or not 0 < d.tpm <= 10**9 or not isinstance(d.models, list) \
            or not all(isinstance(m, str) for m in d.models):
        raise ValueError("bad config")
    if not isinstance(d.deny_output, list) or len(d.deny_output) > 50 or not all(
            isinstance(w, str) and 4 <= len(w) <= 200 for w in d.deny_output):
        raise ValueError("bad deny_output")
    return c


def key_hash(key: str) -> str:
    """Plain SHA-256 is enough because keys are 256-bit random, not passwords."""
    return hashlib.sha256(key.encode()).hexdigest()


class StaticKeys:
    """In-memory keys for tests: {hash: App}."""

    def __init__(self, keys: dict[str, App]):
        self.keys = keys

    async def lookup(self, key: str) -> App | None:
        return self.keys.get(key_hash(key))


class KeyStore:
    def __init__(self, db: Database, ttl: float = CACHE_TTL, clock=time.monotonic,
                 max_cache: int = 10_000):
        self.db, self.ttl, self.clock, self.max = db, ttl, clock, max_cache
        self._cache: OrderedDict[str, tuple[float, App]] = OrderedDict()

    def add_tenant(self, tenant: str) -> None:
        self.db.call(lambda db: db.execute("INSERT INTO tenant(id) VALUES (?)", (tenant,)))

    def add_app(self, app_id: str, tenant: str, **config) -> None:
        validate_config(config)
        self.db.call(lambda db: db.execute("INSERT INTO app VALUES (?,?,?)",
                                           (app_id, tenant, json.dumps(config))))

    def issue(self, app_id: str, role: str = "developer", expires: float | None = None,
              actor: str = "cli") -> tuple[str, str]:
        """Returns (key id, secret). The secret is not recoverable afterwards."""
        if role not in ROLES:
            raise ValueError("unknown role")
        kid, key = uuid.uuid4().hex, "sk-gw-" + secrets.token_urlsafe(32)

        def op(db):
            db.execute("INSERT INTO virtual_key VALUES (?,?,?,?,?,?,?,NULL)",
                       (kid, app_id, key[:12], key_hash(key), role, time.time(), expires))
            emit(db, f"audit:issue:{kid}", "audit",
                 {"actor": actor, "action": "key.issue", "key_id": kid, "app": app_id,
                  "role": role})
        self.db.call(op)
        return kid, key

    def revoke(self, kid: str, actor: str = "cli") -> bool:
        def op(db):
            n = db.execute("UPDATE virtual_key SET revoked=? WHERE id=? AND revoked IS NULL",
                           (time.time(), kid)).rowcount
            if n:
                emit(db, f"audit:revoke:{kid}", "audit",
                     {"actor": actor, "action": "key.revoke", "key_id": kid})
            return n == 1
        ok = self.db.call(op)
        self._cache.clear()
        return ok

    def rotate(self, kid: str, overlap_s: float = 0, actor: str = "cli") -> tuple[str, str]:
        """New key for the same app and role; the old one dies after overlap_s."""
        row = self.db.call(lambda db: db.execute(
            "SELECT app, role, expires FROM virtual_key WHERE id=? AND revoked IS NULL",
            (kid,)).fetchone())
        if row is None:
            raise KeyError(kid)
        new = self.issue(row[0], row[1], row[2], actor)
        if overlap_s <= 0:
            self.revoke(kid, actor)
        else:
            until = time.time() + overlap_s
            self.db.call(lambda db: db.execute(
                "UPDATE virtual_key SET expires=min(coalesce(expires,9e18),?) WHERE id=?",
                (until, kid)))
            self._cache.clear()
        return new

    async def lookup(self, key: str) -> App | None:
        if not key or len(key) > 200:
            return None
        h = key_hash(key)
        hit = self._cache.get(h)
        if hit is None or self.clock() - hit[0] > self.ttl:
            app = await self.db.run(lambda db: self._load(db, h))
            if app is None:
                self._cache.pop(h, None)
                return None
            self._cache[h] = (self.clock(), app)
            if len(self._cache) > self.max:
                self._cache.popitem(last=False)
        else:
            app = hit[1]
        return None if app.expires is not None and time.time() >= app.expires else app

    @staticmethod
    def _load(db: sqlite3.Connection, h: str) -> App | None:
        row = db.execute(
            "SELECT k.id, k.role, k.expires, a.id, a.tenant, a.config FROM virtual_key k"
            " JOIN app a ON a.id=k.app JOIN tenant t ON t.id=a.tenant"
            " WHERE k.hash=? AND k.revoked IS NULL AND t.disabled=0", (h,)).fetchone()
        if row is None:
            return None
        return App(tenant=row[4], id=row[3], role=row[1], key_id=row[0], expires=row[2],
                   **json.loads(row[5]))


def public(app: App) -> dict:
    return asdict(app)
