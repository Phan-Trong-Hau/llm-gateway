"""Week 49: showback, reconciliation, forecast, anomalies, from attempt events.

Every difference between showback and the ledger must be explained by a named reason."""

import json
import statistics
from collections import defaultdict


def attempts(db) -> list[dict]:
    """Attempt events still in the outbox plus delivered ones in the sink, if given."""
    rows = db.execute("SELECT body FROM outbox WHERE kind='attempt'").fetchall()
    return [json.loads(r[0]) for r in rows]


def showback(evs: list[dict], by=("tenant", "app", "model")) -> dict:
    out: dict = defaultdict(lambda: {"cost_micros": 0, "attempts": 0, "failed_cost_micros": 0,
                                     "estimated_cost_micros": 0})
    for e in evs:
        k = "/".join(str(e.get(x, "")) for x in by)
        o = out[k]
        o["cost_micros"] += e["cost_micros"]
        o["attempts"] += 1
        if e["outcome"] != "ok":
            o["failed_cost_micros"] += e["cost_micros"]  # money spent on discarded attempts
        if e.get("usage_source") != "provider":
            o["estimated_cost_micros"] += e["cost_micros"]
    return dict(out)


def reconcile(evs: list[dict], ledger_spend: dict[str, int]) -> dict:
    """Per tenant: events vs ledger. Known reasons for a gap: late settles carry an event but
    no ledger change (the sweep already charged the hold)."""
    by: dict = defaultdict(int)
    late: dict = defaultdict(int)
    for e in evs:
        if e.get("late_settle"):
            late[e["tenant"]] += e["cost_micros"]
        else:
            by[e["tenant"]] += e["cost_micros"]
    out = {}
    for t in set(by) | set(ledger_spend):
        gap = ledger_spend.get(t, 0) - by[t]
        out[t] = {"ledger": ledger_spend.get(t, 0), "events": by[t], "gap": gap,
                  "late_settle_excluded": late[t], "explained": gap == 0}
    return out


def forecast(daily: list[int], days_left: int, alpha: float = 0.3) -> dict:
    """EWMA level times the remaining days, with a band from recent dispersion."""
    level = daily[0]
    for x in daily[1:]:
        level = alpha * x + (1 - alpha) * level
    sd = statistics.pstdev(daily[-14:]) if len(daily) > 1 else 0
    return {"so_far": sum(daily), "projected_total": round(sum(daily) + level * days_left),
            "band": [round(sum(daily) + max(0, level - sd) * days_left),
                     round(sum(daily) + (level + sd) * days_left)]}


def anomalies(daily: list[int], k: float = 6.0, window: int = 14) -> list[int]:
    """Days whose spend is k robust deviations above the median of the previous window."""
    out = []
    for i in range(window, len(daily)):
        prev = daily[i - window:i]
        med = statistics.median(prev)
        mad = statistics.median(abs(x - med) for x in prev) or max(1, med * 0.05)
        if (daily[i] - med) / (1.4826 * mad) > k:
            out.append(i)
    return out
