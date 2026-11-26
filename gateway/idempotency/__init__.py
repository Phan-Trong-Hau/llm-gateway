"""Idempotency-Key: one charge per key at the gateway. It cannot promise anything about how
many times the provider billed: a crash after the provider call leaves the outcome unknown."""

import json
import time
import uuid
from dataclasses import dataclass

from gateway.crypto import Box
from gateway.db import Database

TTL = 24 * 3600


class Conflict(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Claim:
    scope: str
    owner: str
    tenant: str
    replay: dict | None = None


class Idempotency:
    def __init__(self, db: Database, box: Box, clock=time.time):
        self.db, self.box, self.clock = db, box, clock

    async def begin(self, tenant: str, app: str, key: str, body: bytes, lease_s: float) -> Claim:
        scope = self.box.mac("idem", json.dumps([tenant, app, key]).encode())
        body_hash, owner = self.box.mac("idem-body", body), uuid.uuid4().hex
        now = self.clock()

        def op(db):
            row = db.execute("SELECT body_hash,state,lease,expires,result FROM idem WHERE"
                             " scope=?", (scope,)).fetchone()
            if row and row[3] > now:
                if row[0] != body_hash:
                    return "mismatch", None
                if row[1] == "in_progress":
                    return ("unknown" if row[2] <= now else "in_progress"), None
                return "replay", row[4]
            db.execute("INSERT OR REPLACE INTO idem VALUES (?,?,'in_progress',?,?,?,NULL)",
                       (scope, body_hash, now + lease_s, now + TTL, owner))
            return "new", None
        state, blob = await self.db.run(op)
        if state == "mismatch":
            raise Conflict("idempotency_body_mismatch")
        if state == "in_progress":
            raise Conflict("idempotency_in_progress")
        if state == "unknown":
            raise Conflict("idempotency_outcome_unknown")  # crashed: a new key is required
        replay = json.loads(self.box.open(tenant, scope, blob)) if state == "replay" else None
        return Claim(scope, owner, tenant, replay)

    def finish(self, c: Claim, result: dict):
        """result is either a completion or an error; both replay verbatim."""
        state = "failed" if "error" in result else "done"
        blob = self.box.seal(c.tenant, c.scope, json.dumps(result).encode())
        return self.db.submit(lambda db: db.execute(
            "UPDATE idem SET state=?, result=? WHERE scope=? AND owner=?",
            (state, blob, c.scope, c.owner)), critical=True)

    def release(self, c: Claim):
        """Rejected before any provider call: nothing was charged, the key may be reused."""
        return self.db.submit(lambda db: db.execute(
            "DELETE FROM idem WHERE scope=? AND owner=? AND state='in_progress'",
            (c.scope, c.owner)), critical=True)

    def purge(self):
        now = self.clock()
        return self.db.submit(lambda db: db.execute(
            "DELETE FROM idem WHERE expires<=?", (now,)).rowcount)
