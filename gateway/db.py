"""One SQLite writer thread with group commit.

Submitting is synchronous and never blocks the event loop, so a cancelled request can still
enqueue its settlement. A future resolves only after the COMMIT that contains the operation.
"""

import asyncio
import contextlib
import fcntl
import os
import queue
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import Future

SCHEMA = """
CREATE TABLE IF NOT EXISTS entry(tx TEXT NOT NULL, account TEXT NOT NULL, amount INT NOT NULL);
CREATE INDEX IF NOT EXISTS entry_acc ON entry(account);
CREATE TABLE IF NOT EXISTS txn(id TEXT PRIMARY KEY, created REAL);
CREATE TABLE IF NOT EXISTS snapshot(account TEXT PRIMARY KEY, upto INT, amount INT);
CREATE TABLE IF NOT EXISTS hold(id TEXT PRIMARY KEY, tenant TEXT, amount INT, expires REAL,
  state TEXT, meta TEXT);
CREATE INDEX IF NOT EXISTS hold_open ON hold(state, expires) WHERE state='open';
CREATE TABLE IF NOT EXISTS recon(id TEXT PRIMARY KEY, reason TEXT, detail TEXT, created REAL);
CREATE TRIGGER IF NOT EXISTS entry_immutable_u BEFORE UPDATE ON entry
  BEGIN SELECT RAISE(ABORT,'ledger entries are immutable'); END;
CREATE TRIGGER IF NOT EXISTS entry_immutable_d BEFORE DELETE ON entry
  BEGIN SELECT RAISE(ABORT,'ledger entries are immutable'); END;

CREATE TABLE IF NOT EXISTS outbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE,
  kind TEXT, body TEXT, created REAL);

CREATE TABLE IF NOT EXISTS price_version(id TEXT PRIMARY KEY, model TEXT NOT NULL,
  valid_from REAL NOT NULL, valid_to REAL, currency TEXT NOT NULL,
  input_per_million INT NOT NULL CHECK(input_per_million>=0),
  output_per_million INT NOT NULL CHECK(output_per_million>=0),
  cached_per_million INT NOT NULL CHECK(cached_per_million>=0), source_url TEXT NOT NULL,
  CHECK (valid_to IS NULL OR valid_to > valid_from));
CREATE TRIGGER IF NOT EXISTS price_overlap_i BEFORE INSERT ON price_version
WHEN EXISTS (SELECT 1 FROM price_version p WHERE p.model=NEW.model
  AND p.valid_from < coalesce(NEW.valid_to, 9e18)
  AND NEW.valid_from < coalesce(p.valid_to, 9e18))
BEGIN SELECT RAISE(ABORT,'overlapping price interval'); END;
CREATE TRIGGER IF NOT EXISTS price_overlap_u BEFORE UPDATE ON price_version
WHEN EXISTS (SELECT 1 FROM price_version p WHERE p.model=NEW.model AND p.id<>NEW.id
  AND p.valid_from < coalesce(NEW.valid_to, 9e18)
  AND NEW.valid_from < coalesce(p.valid_to, 9e18))
BEGIN SELECT RAISE(ABORT,'overlapping price interval'); END;

CREATE TABLE IF NOT EXISTS tenant(id TEXT PRIMARY KEY, disabled INT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS app(id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenant(id),
  config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS virtual_key(id TEXT PRIMARY KEY, app TEXT NOT NULL REFERENCES app(id),
  prefix TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, role TEXT NOT NULL, created REAL NOT NULL,
  expires REAL, revoked REAL);

CREATE TABLE IF NOT EXISTS idem(scope TEXT PRIMARY KEY, body_hash TEXT NOT NULL,
  state TEXT NOT NULL, lease REAL NOT NULL, expires REAL NOT NULL, owner TEXT NOT NULL,
  result BLOB);
CREATE INDEX IF NOT EXISTS idem_exp ON idem(expires);

CREATE TABLE IF NOT EXISTS policy(version INTEGER PRIMARY KEY, body TEXT NOT NULL,
  author TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL, gate TEXT, signature TEXT,
  approver TEXT, activated REAL, CHECK (approver IS NULL OR approver <> author));
CREATE UNIQUE INDEX IF NOT EXISTS policy_one_active ON policy(state) WHERE state='active';
CREATE TABLE IF NOT EXISTS policy_event(id INTEGER PRIMARY KEY, version INT, actor TEXT,
  action TEXT, reason TEXT, at REAL);
"""


class Unavailable(Exception):
    """The durable store cannot accept work. Callers must fail closed."""


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


class Database:
    def __init__(self, path: str, max_batch: int = 128, max_queue: int = 5000):
        self.path, self.max_batch, self.max_queue = path, max_batch, max_queue
        con = connect(path)
        con.executescript(SCHEMA)
        con.close()
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self._closed = False
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def submit(self, fn: Callable, critical: bool = False) -> Future:
        """fn(connection) runs inside a transaction. critical work ignores the queue bound:
        it is already bounded by the number of admitted holds."""
        f: Future = Future()
        f.set_running_or_notify_cancel()  # a cancelled waiter must not cancel the write
        with self._lock:
            if self._closed or (not critical and self._q.qsize() >= self.max_queue):
                f.set_exception(Unavailable("db"))
                return f
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, daemon=True, name="db-writer")
                self._thread.start()
            self._q.put((fn, f))
        return f

    def call(self, fn: Callable, critical: bool = False):
        return self.submit(fn, critical).result()

    async def run(self, fn: Callable, critical: bool = False):
        return await asyncio.wrap_future(self.submit(fn, critical))

    def depth(self) -> int:
        return self._q.qsize()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            t = self._thread
            self._q.put(None)
        if t:
            t.join(30)

    def _loop(self) -> None:
        db = None
        lock = os.open(self.path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        stop = False
        while not stop:
            batch = []
            item = self._q.get()
            while True:
                if item is None:
                    stop = True
                    break
                batch.append(item)
                if len(batch) >= self.max_batch:
                    break
                try:
                    item = self._q.get_nowait()
                except queue.Empty:
                    break
            done: list[tuple[Future, object, BaseException | None]] = []
            try:
                if db is None:
                    db = connect(self.path)
                # SQLite's busy handler polls with sleeps up to 100 ms. A blocking file lock hands
                # the turn to the next gateway process at once; the kernel drops it on death.
                fcntl.flock(lock, fcntl.LOCK_EX)
                db.execute("BEGIN IMMEDIATE")
                for fn, f in batch:
                    db.execute("SAVEPOINT op")
                    try:
                        done.append((f, fn(db), None))
                    except Exception as e:
                        if not db.in_transaction:
                            raise  # disk full and similar destroy the whole transaction
                        db.execute("ROLLBACK TO op")
                        if isinstance(e, sqlite3.DatabaseError) and not isinstance(
                                e, sqlite3.IntegrityError):
                            e = Unavailable(type(e).__name__)  # disk full, I/O error, corrupt
                        done.append((f, None, e))
                    db.execute("RELEASE op")
                db.execute("COMMIT")
            except Exception as e:  # noqa: BLE001
                if db is not None:
                    with contextlib.suppress(Exception):
                        if db.in_transaction:
                            db.execute("ROLLBACK")
                    with contextlib.suppress(Exception):
                        db.close()
                db = None
                for _, f in batch:
                    f.set_exception(Unavailable(type(e).__name__))
                continue
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
            for f, value, exc in done:
                f.set_exception(exc) if exc else f.set_result(value)
        if db is not None:
            db.close()
        os.close(lock)


@contextlib.contextmanager
def direct_tx(path: str):
    """Synchronous transaction for tests, tools and one-off scripts."""
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.close()
