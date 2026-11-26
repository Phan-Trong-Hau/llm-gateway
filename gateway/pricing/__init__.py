"""Prices valid over time. Integer micro-dollars per million tokens; no floats, round up."""

import time
import uuid
from dataclasses import dataclass

from gateway.db import Database


@dataclass(frozen=True)
class Price:
    input: int
    output: int
    cached: int
    version: str = "static"

    def cost(self, tin: int, tout: int, cached: int = 0) -> int:
        cached = min(max(cached, 0), tin)
        n = (tin - cached) * self.input + cached * self.cached + tout * self.output
        return -(-n // 1_000_000)  # ceil: never under-charge by rounding


class PriceBook:
    def __init__(self, db: Database):
        self.db = db
        self._rows: dict[str, list[tuple]] = {}
        self._loaded = -1e9

    def add(self, model: str, input: int, output: int, cached: int, valid_from: float,
            source_url: str, currency: str = "USD") -> str:
        """Closes the currently open interval at valid_from, atomically."""
        if not all(isinstance(x, int) and x >= 0 for x in (input, output, cached)):
            raise ValueError("prices are non-negative integers")
        if currency != "USD":
            raise ValueError("only USD")  # mixing currencies needs separate ledger accounts
        pid = uuid.uuid4().hex

        def op(db):
            db.execute("UPDATE price_version SET valid_to=? WHERE model=? AND valid_to IS NULL"
                       " AND valid_from<?", (valid_from, model, valid_from))
            db.execute("INSERT INTO price_version VALUES (?,?,?,NULL,?,?,?,?,?)",
                       (pid, model, valid_from, currency, input, output, cached, source_url))
        self.db.call(op)
        self._loaded = -1e9
        return pid

    def refresh(self) -> None:
        rows = self.db.call(lambda db: db.execute(
            "SELECT model,valid_from,valid_to,input_per_million,output_per_million,"
            "cached_per_million,id FROM price_version").fetchall())
        book: dict[str, list[tuple]] = {}
        for r in rows:
            book.setdefault(r[0], []).append(r[1:])
        self._rows, self._loaded = book, time.monotonic()

    def at(self, model: str, when: float) -> Price | None:
        """None means 'not priced': callers with a hard cap must not use the model."""
        if self._loaded < 0:
            self.refresh()
        for start, end, i, o, c, pid in self._rows.get(model, ()):
            if start <= when and (end is None or when < end):
                return Price(i, o, c, pid)
        return None


def reconcile_usage(events: list[dict], book: PriceBook, tolerance: float = 0.0) -> list[dict]:
    """Recompute each attempt with the price valid when it started; return mismatches."""
    bad = []
    for e in events:
        if e.get("usage_source") != "provider":
            continue
        p = book.at(e["model"], e["started_at"])
        want = None if p is None else p.cost(e["input_tokens"], e["output_tokens"],
                                             e.get("cached_tokens", 0))
        if want is None or abs(want - e["cost_micros"]) > tolerance * max(want, 1):
            bad.append({"attempt_id": e["attempt_id"], "charged": e["cost_micros"],
                        "recomputed": want})
    return bad
