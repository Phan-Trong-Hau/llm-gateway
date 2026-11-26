"""Weeks 29-33: baselines, rule router, learned router, cascade, on author-written tasks with
labels from two local models. Prices are INVENTED demo numbers (local models cost nothing);
they only fix a cost ratio of 3x between the two tiers.

Every method is scored with the same function: total cost includes discarded attempts."""

import json
import math
import random
import sys
import time

from eval.splits import open_locked, rows
from gateway.pricing import Price
from gateway.router import FEATURES, features, rules_hard

PRICES = {"cheap": Price(100_000, 200_000, 100_000), "strong": Price(300_000, 600_000, 300_000)}


def cost(x, m):
    return PRICES[m].cost(x[m]["in"], x[m]["out"])


def outcome(x, plan):
    """plan: list of models tried in order; the last one answers."""
    c = sum(cost(x, m) for m in plan)
    s = sum(x[m]["seconds"] for m in plan)
    return x[plan[-1]]["correct"], c, s


def cascade_escalates(x) -> bool:
    """Uncertainty signal available after the cheap call, without the gold answer: a long,
    reasoning-style reply (more than 40 output tokens) or no line that is a bare answer."""
    out = x["cheap"]["output"].strip()
    return x["cheap"]["out"] > 40 or len(out.splitlines()) > 3


def methods(train, threshold=0.5, weights=None, rules=None, seed=0):
    rng = random.Random(seed)
    return {
        "cheap": lambda x: ["cheap"],
        "strong": lambda x: ["strong"],
        "random50": lambda x: [rng.choice(["cheap", "strong"])],
        "oracle": lambda x: ["cheap"] if x["cheap"]["correct"] or not x["strong"]["correct"]
        else ["strong"],
        "rules": lambda x: ["strong" if rules_hard(rules, x["prompt"])[0] else "cheap"],
        "logistic": lambda x: ["strong" if p(weights, x) >= threshold else "cheap"],
        "cascade": lambda x: ["cheap", "strong"] if cascade_escalates(x) else ["cheap"],
    }


def score(rs, fn):
    o = [outcome(x, fn(x)) for x in rs]
    return {"acc": sum(a for a, _, _ in o) / len(o), "cost": sum(c for _, c, _ in o),
            "seconds": sum(s for _, _, s in o), "n": len(o)}


def p(w, x):
    f = features(x["prompt"])
    z = w["bias"] + sum(w[k] * f[k] for k in FEATURES)
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def fit(train, l2=0.1, steps=3000, lr=0.3):
    """Label: the cheap model is wrong (what routing to strong could fix)."""
    w = {"bias": 0.0, **dict.fromkeys(FEATURES, 0.0)}
    data = [(features(x["prompt"]), 0.0 if x["cheap"]["correct"] else 1.0) for x in train]
    for _ in range(steps):
        g = dict.fromkeys(w, 0.0)
        for f, y in data:
            z = w["bias"] + sum(w[k] * f[k] for k in FEATURES)
            e = 1 / (1 + math.exp(-max(-30, min(30, z)))) - y
            g["bias"] += e
            for k in FEATURES:
                g[k] += e * f[k]
        for k in w:  # noqa: PLC0206
            w[k] -= lr * (g[k] / len(data) + (l2 * w[k] if k != "bias" else 0))
    return {k: round(v, 4) for k, v in w.items()}


def ece(w, rs, bins=5):
    ps = [(p(w, x), 0.0 if x["cheap"]["correct"] else 1.0) for x in rs]
    tot = 0.0
    for b in range(bins):
        sel = [(a, y) for a, y in ps if b / bins <= a < (b + 1) / bins or (b == bins - 1 and a == 1)]
        if sel:
            tot += len(sel) / len(ps) * abs(sum(a for a, _ in sel) / len(sel)
                                            - sum(y for _, y in sel) / len(sel))
    return round(tot, 4)


def cluster_bootstrap(rs, fa, fb, n=2000, seed=1):
    """Paired accuracy difference (a - b), resampling whole families."""
    fams = sorted({x["family"] for x in rs})
    by = {f: [x for x in rs if x["family"] == f] for f in fams}
    rng, ds = random.Random(seed), []
    for _ in range(n):
        s = [x for f in rng.choices(fams, k=len(fams)) for x in by[f]]
        ds.append(sum(outcome(x, fa(x))[0] - outcome(x, fb(x))[0] for x in s) / len(s))
    ds.sort()
    d = sum(outcome(x, fa(x))[0] - outcome(x, fb(x))[0] for x in rs) / len(rs)
    return {"diff": round(d, 4), "ci90": [round(ds[int(.05 * n)], 4), round(ds[int(.95 * n)], 4)],
            "clusters": len(fams)}


RULES = [{"feature": "has_math_op", "op": ">=", "value": 1},
         {"feature": "asks_count", "op": ">=", "value": 1},
         {"feature": "has_list", "op": ">=", "value": 1}]


def ablation(train):
    full = score(train, methods(train, rules=RULES)["rules"])
    out = {"all_rules": full}
    for i, r in enumerate(RULES):
        rest = RULES[:i] + RULES[i + 1:]
        out[f"without_{r['feature']}"] = score(train, methods(train, rules=rest)["rules"])
    return out


def pick_threshold(w, valid, strong_acc, delta):
    """Cheapest threshold whose valid accuracy is within delta of always-strong."""
    best = None
    for t in [i / 20 for i in range(1, 20)]:
        s = score(valid, methods(valid, t, w, RULES)["logistic"])
        if s["acc"] >= strong_acc - delta and (best is None or s["cost"] < best[1]["cost"]):
            best = (t, s)
    return best


def report(name, rs, w, t):
    ms = methods(rs, t, w, RULES)
    base = score(rs, ms["strong"])
    res = {}
    for k, f in ms.items():
        s = score(rs, f)
        s["cost_vs_strong"] = round(s["cost"] / base["cost"], 3)
        s["regret_vs_oracle"] = round(score(rs, ms["oracle"])["acc"] - s["acc"], 4)
        res[k] = {a: (round(b, 4) if isinstance(b, float) else b) for a, b in s.items()}
    t0 = time.perf_counter()
    for x in rs * 20:
        p(w, x)
    res["_decision_us"] = round((time.perf_counter() - t0) / (20 * len(rs)) * 1e6, 1)
    front, pts = [], sorted(((v["cost"], v["acc"], k) for k, v in res.items()
                             if isinstance(v, dict) and k != "oracle"))
    for c, a, k in pts:
        if not front or a > front[-1][1]:
            front.append((c, a, k))
    res["_pareto"] = [k for _, _, k in front]
    print(name, json.dumps(res))
    return res


def main(which):
    train, valid = rows("train"), rows("valid")
    w = fit(train)
    strong_v = score(valid, methods(valid)["strong"])["acc"]
    pre = json.load(open("eval/prereg.json")) if which == "locked" else {"delta": 0.03}
    t, _ = pick_threshold(w, valid, strong_v, pre["delta"]) or (0.5, None)
    out = {"weights": w, "threshold": t, "ece_train": ece(w, train), "ece_valid": ece(w, valid),
           "ablation_train": ablation(train), "train": report("train", train, w, t),
           "valid": report("valid", valid, w, t)}
    if which == "locked":
        lk = open_locked("final evaluation of frozen router (week 37/52)")
        ms = methods(lk, pre["threshold"], pre["weights"], RULES)
        out = {"locked": report("locked", lk, pre["weights"], pre["threshold"]),
               "ni_logistic_vs_strong": cluster_bootstrap(lk, ms["logistic"], ms["strong"]),
               "ni_cascade_vs_strong": cluster_bootstrap(lk, ms["cascade"], ms["strong"])}
    json.dump(out, open(f"eval/data/route_{which}.json", "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dev")
