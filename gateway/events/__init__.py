"""Transactional outbox: money events commit with the ledger change that caused them."""

import asyncio
import gzip
import json
import logging
import os
import sqlite3
import time
import uuid

from gateway.db import Database

log = logging.getLogger("gateway.events")


def outbox_full(db, cap: int) -> bool:
    lo, hi = db.execute("SELECT coalesce(min(seq),0), coalesce(max(seq),-1) FROM outbox"
                        ).fetchone()
    return hi - lo + 1 > cap  # span is an upper bound on the row count, and O(1)


def emit(db, event_id: str, kind: str, body: dict) -> None:
    db.execute("INSERT OR IGNORE INTO outbox(id,kind,body,created) VALUES (?,?,?,?)",
               (event_id, kind, json.dumps(body, ensure_ascii=False), time.time()))


class Outbox:
    """soft_cap: above it detailed (non-money) events are dropped and counted, never money."""

    def __init__(self, db: Database, soft_cap: int = 100_000):
        self.db, self.soft_cap, self.dropped = db, soft_cap, 0

    def submit(self, kind: str, body: dict, money: bool = False, event_id: str | None = None):
        eid = event_id or f"{kind}:{uuid.uuid4().hex}"

        def op(db):
            if not money and outbox_full(db, self.soft_cap):
                self.dropped += 1
                return None
            emit(db, eid, kind, body)
            return eid
        return self.db.submit(op, critical=money)


class SqliteSink:
    """Idempotent on event id, so at-least-once delivery gives exactly-once effect."""

    def __init__(self, path: str):
        self.con = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("CREATE TABLE IF NOT EXISTS event(id TEXT PRIMARY KEY, kind TEXT,"
                         " body TEXT, created REAL)")
        self.con.execute("CREATE INDEX IF NOT EXISTS event_created ON event(created)")

    def write(self, rows: list[tuple]) -> None:
        self.con.execute("BEGIN")
        try:
            self.con.executemany("INSERT OR IGNORE INTO event VALUES (?,?,?,?)", rows)
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK")
            raise

    def compact(self, older_than_s: float, directory: str) -> int:
        """Move old events to a gzip JSONL archive. File is fsynced before rows are deleted."""
        cut = time.time() - older_than_s
        rows = self.con.execute("SELECT id,kind,body,created FROM event WHERE created<?",
                                (cut,)).fetchall()
        if not rows:
            return 0
        os.makedirs(directory, mode=0o700, exist_ok=True)
        path = os.path.join(directory, f"events-{int(cut)}-{uuid.uuid4().hex[:6]}.jsonl.gz")
        with open(path, "xb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb") as z:
                for i, k, b, c in rows:
                    z.write((json.dumps({"id": i, "kind": k, "body": json.loads(b),
                                         "created": c}) + "\n").encode())
            raw.flush()
            os.fsync(raw.fileno())
        self.con.execute("BEGIN")
        self.con.executemany("DELETE FROM event WHERE id=?", [(r[0],) for r in rows])
        self.con.execute("COMMIT")
        return len(rows)

    def close(self):
        self.con.close()


class Worker:
    """Deliver, then acknowledge. A crash between the two redelivers."""

    def __init__(self, db: Database, sink, batch: int = 500, interval: float = 0.2):
        self.db, self.sink, self.batch, self.interval = db, sink, batch, interval
        self.failures = 0

    async def drain_once(self) -> int:
        rows = await self.db.run(lambda db: db.execute(
            "SELECT seq,id,kind,body,created FROM outbox ORDER BY seq LIMIT ?",
            (self.batch,)).fetchall())
        if not rows:
            return 0
        await asyncio.to_thread(self.sink.write, [r[1:] for r in rows])
        await self.db.run(lambda db: db.executemany(
            "DELETE FROM outbox WHERE seq=?", [(r[0],) for r in rows]).rowcount, critical=True)
        return len(rows)

    async def run(self) -> None:
        while True:
            try:
                n = await self.drain_once()
            except Exception as e:  # noqa: BLE001 - keep retrying; outbox is durable and bounded
                self.failures += 1
                log.warning("outbox delivery failed: %s", type(e).__name__)
                n = 0
                await asyncio.sleep(min(5, 0.2 * 2 ** min(self.failures, 5)))
            if n < self.batch:
                await asyncio.sleep(self.interval)
