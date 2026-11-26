"""Double-entry budget ledger, integer micro-dollars. Reserve first, settle once."""

import json
import time
from concurrent.futures import Future

from gateway.db import Database, Unavailable, direct_tx
from gateway.events import emit, outbox_full

__all__ = ["BudgetExceeded", "Ledger", "Unavailable"]
SNAPSHOT_EVERY = 500


class BudgetExceeded(Exception):
    pass


def post(db, tx: str, *lines: tuple[str, int]) -> None:
    if sum(a for _, a in lines) != 0:
        raise AssertionError("unbalanced transaction")
    db.execute("INSERT INTO txn VALUES (?,?)", (tx, time.time()))
    db.executemany("INSERT INTO entry VALUES (?,?,?)", [(tx, acc, a) for acc, a in lines])


def balance(db, account: str) -> int:
    """Immutable entries are the truth. A snapshot only shortens the scan and is rebuildable."""
    row = db.execute("SELECT upto, amount FROM snapshot WHERE account=?", (account,)).fetchone()
    upto, base = row or (0, 0)
    n, s, last = db.execute("SELECT count(*), coalesce(sum(amount),0), max(rowid) FROM entry"
                            " WHERE account=? AND rowid>?", (account, upto)).fetchone()
    if n > SNAPSHOT_EVERY:
        db.execute("INSERT INTO snapshot VALUES (?,?,?) ON CONFLICT(account) DO UPDATE SET"
                   " upto=excluded.upto, amount=excluded.amount", (account, last, base + s))
    return base + s


class Ledger:
    def __init__(self, path: str, db: Database | None = None, max_outbox: int = 200_000):
        self.path, self.db = path, db or Database(path)
        self.max_outbox = max_outbox

    def tx(self):
        return direct_tx(self.path)

    def balance(self, account: str) -> int:
        return self.db.call(lambda db: balance(db, account))

    def fund(self, tx: str, tenant: str, amount: int) -> None:
        if amount <= 0:
            raise ValueError("amount must be positive")
        self.db.call(lambda db: post(db, f"fund:{tx}", (f"avail:{tenant}", amount),
                                     ("funding", -amount)))

    # --- reserve / settle ---
    def submit_reserve(self, rid: str, tenant: str, amount: int, ttl: float = 300,
                       meta: dict | None = None) -> Future:
        if amount < 0:
            raise ValueError("negative reservation")

        def op(db):
            if outbox_full(db, self.max_outbox):
                raise Unavailable("outbox_full")  # stop intake before losing money events
            if balance(db, f"avail:{tenant}") < amount:
                raise BudgetExceeded
            post(db, f"reserve:{rid}", (f"avail:{tenant}", -amount), (f"held:{tenant}", amount))
            db.execute("INSERT INTO hold VALUES (?,?,?,?,'open',?)",
                       (rid, tenant, amount, time.time() + ttl, json.dumps(meta or {})))
        return self.db.submit(op)

    def reserve(self, rid: str, tenant: str, amount: int, ttl: float = 300) -> None:
        self.submit_reserve(rid, tenant, amount, ttl).result()

    def submit_settle(self, rid: str, cost: int, event: dict | None = None,
                      recon: str | None = None) -> Future:
        """Settlement, its event and any reconciliation item commit together or not at all."""
        if cost < 0:
            raise ValueError("negative cost")

        def op(db):
            ok = self._settle(db, rid, cost)
            if event is not None:
                emit(db, f"attempt:{rid}", "attempt", {**event, "late_settle": not ok})
            why = recon if ok else "late_settle"
            if why and (ok or event is not None):
                db.execute("INSERT OR IGNORE INTO recon VALUES (?,?,?,?)",
                           (rid, why, json.dumps({"cost": cost}), time.time()))
            return ok
        return self.db.submit(op, critical=True)

    def settle(self, rid: str, cost: int) -> None:
        """Idempotent. Overrun past the hold is charged (may go negative) rather than hidden."""
        self.submit_settle(rid, cost).result()

    @staticmethod
    def _settle(db, rid, cost) -> bool:
        row = db.execute("SELECT tenant, amount FROM hold WHERE id=? AND state='open'",
                         (rid,)).fetchone()
        if row is None:
            return False
        t, held = row
        post(db, f"settle:{rid}", (f"held:{t}", -held), (f"spend:{t}", cost),
             (f"avail:{t}", held - cost))
        db.execute("UPDATE hold SET state='settled' WHERE id=?", (rid,))
        return True

    def refund(self, ref: str, tenant: str, amount: int) -> None:
        """Compensating entry; original entries are never edited."""
        if amount <= 0:
            raise ValueError("amount must be positive")
        self.db.call(lambda db: post(db, f"refund:{ref}", (f"avail:{tenant}", amount),
                                     (f"spend:{tenant}", -amount)))

    def submit_sweep(self, now: float | None = None) -> Future:
        def op(db):
            rows = db.execute("SELECT id, amount, meta FROM hold WHERE state='open' AND"
                              " expires<=?", (time.time() if now is None else now,)).fetchall()
            for rid, amount, meta in rows:
                self._settle(db, rid, amount)
                emit(db, f"swept:{rid}", "attempt", {
                    **json.loads(meta or "{}"), "attempt_id": rid, "outcome": "orphaned",
                    "usage_source": "unknown", "cost_micros": amount})
                db.execute("INSERT OR IGNORE INTO recon VALUES (?,?,?,?)",
                           (rid, "orphaned_hold", json.dumps({"cost": amount}), time.time()))
            return len(rows)
        return self.db.submit(op, critical=True)

    def sweep(self, now: float | None = None) -> int:
        """Orphaned holds (crash): usage unknown, so conservatively charge the full hold."""
        return self.submit_sweep(now).result()

    def reconcile(self) -> dict:
        """Every figure must be zero for a healthy ledger."""
        def op(db):
            total = db.execute("SELECT coalesce(sum(amount),0) FROM entry").fetchone()[0]
            bad_tx = db.execute("SELECT count(*) FROM (SELECT tx FROM entry GROUP BY tx"
                                " HAVING sum(amount)<>0)").fetchone()[0]
            held = db.execute("SELECT coalesce(sum(amount),0) FROM entry WHERE account LIKE"
                              " 'held:%'").fetchone()[0]
            holds = db.execute("SELECT coalesce(sum(amount),0) FROM hold WHERE state='open'"
                               ).fetchone()[0]
            snap = 0
            for acc, upto, amt in db.execute("SELECT * FROM snapshot").fetchall():
                snap += amt != db.execute("SELECT coalesce(sum(amount),0) FROM entry WHERE"
                                          " account=? AND rowid<=?", (acc, upto)).fetchone()[0]
            orphan = db.execute("SELECT count(*) FROM entry WHERE tx NOT IN"
                                " (SELECT id FROM txn)").fetchone()[0]
            return {"total": total, "unbalanced_tx": bad_tx, "held_minus_holds": held - holds,
                    "bad_snapshots": snap, "entries_without_txn": orphan}
        return self.db.call(op)
