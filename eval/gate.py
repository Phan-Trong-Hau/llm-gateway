"""Week 37: non-inferiority gate. Used by POST /admin/v1/policies/{v}/evaluate on the VALID split
(the locked split is never used by the endpoint).

Pass iff  lower bound of the 90% cluster-bootstrap CI of (new - baseline) accuracy > -delta
     and  cost(new) <= (1 - min_saving) * cost(baseline)
     and  no family loses more than family_guard accuracy (guardrail per group)."""

import json
from pathlib import Path

from eval.route import cluster_bootstrap, outcome, p
from gateway.router import rules_hard

PREREG = Path("eval/prereg.json")


def plan_for(body: dict):
    """Two tiers only in this evaluation: the model named 'strong' and the cheapest."""
    r = body.get("router") or {"kind": "cheapest"}
    default = body.get("default", "")
    if r["kind"] == "cheapest":
        tier = "strong" if "strong" in default and not body.get("classes") else "cheap"
        return lambda x: [tier]
    if r["kind"] == "rules":
        return lambda x: ["strong" if rules_hard(r["rules"], x["prompt"])[0] else "cheap"]
    return lambda x: ["strong" if p(r["weights"], x) >= r["threshold"] else "cheap"]


def gate(body: dict, baseline: dict, rows: list[dict], delta: float, min_saving: float,
         family_guard: float) -> dict:
    fa, fb = plan_for(body), plan_for(baseline)
    ni = cluster_bootstrap(rows, fa, fb)
    cost_a = sum(outcome(x, fa(x))[1] for x in rows)
    cost_b = sum(outcome(x, fb(x))[1] for x in rows)
    fams = sorted({x["family"] for x in rows})
    worst = min(sum(outcome(x, fa(x))[0] - outcome(x, fb(x))[0] for x in rows
                    if x["family"] == f) / sum(x["family"] == f for x in rows) for f in fams)
    checks = {"non_inferior": ni["ci90"][0] > -delta,
              "saves_enough": cost_a <= (1 - min_saving) * cost_b,
              "family_guard": worst >= -family_guard}
    return {"pass": all(checks.values()), "checks": checks, "diff": ni,
            "cost_ratio": round(cost_a / cost_b, 4) if cost_b else None,
            "worst_family_diff": round(worst, 4), "n": len(rows), "split": "valid"}


def make_gate(baseline_fn):
    def run(body):
        from eval.splits import rows
        pre = json.loads(PREREG.read_text())
        return gate(body, baseline_fn(), rows("valid"), pre["delta"], pre["min_saving"],
                    pre["family_guard"])
    return run
