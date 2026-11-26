"""Week 38: off-policy evaluation in a simulation where the truth is known.

Contexts are request types, actions are models. Logging policy is epsilon-greedy with recorded
propensities. We estimate the value of a different target policy with IPS, SNIPS and DR and
compare with its true value. A deterministic logger has no support: IPS cannot see the action."""

import random

TYPES, ACTIONS = 4, 2
Q = [[0.9, 0.95], [0.5, 0.85], [0.7, 0.72], [0.2, 0.6]]  # P(correct | type, model)
COST = [1.0, 3.0]
LAMBDA = 0.1


def reward(t, a, rng):
    return float(rng.random() < Q[t][a]) - LAMBDA * COST[a]


def true_value(pi):
    return sum(sum(pi(t)[a] * (Q[t][a] - LAMBDA * COST[a]) for a in range(ACTIONS))
               for t in range(TYPES)) / TYPES


def log(n, eps, rng):
    out = []
    for _ in range(n):
        t = rng.randrange(TYPES)
        greedy = 0 if t in (0, 2) else 1
        probs = [eps / 2 + (1 - eps) * (a == greedy) for a in range(ACTIONS)]
        a = 0 if rng.random() < probs[0] else 1
        out.append((t, a, probs[a], reward(t, a, rng)))
    return out


def estimates(data, pi, model):
    ips = [pi(t)[a] / p * r for t, a, p, r in data]
    w = [pi(t)[a] / p for t, a, p, _ in data]
    dr = [sum(pi(t)[b] * model[t][b] for b in range(ACTIONS))
          + pi(t)[a] / p * (r - model[t][a]) for t, a, p, r in data]
    return {"ips": sum(ips) / len(data), "snips": sum(ips) / sum(w) if sum(w) else float("nan"),
            "dr": sum(dr) / len(data)}


def fitted(data):
    s = [[[0.0, 0] for _ in range(ACTIONS)] for _ in range(TYPES)]
    for t, a, _, r in data:
        s[t][a][0] += r
        s[t][a][1] += 1
    return [[x / n if n else 0.0 for x, n in row] for row in s]


def run(seed=38, n=5000, reps=200):
    def target(t):
        return [0.0, 1.0] if t in (1, 3) else [1.0, 0.0]

    def target2(t):  # always strong: rarely logged for types 0 and 2
        return [0.0, 1.0]
    res = {}
    for name, pi in (("route_hard_to_strong", target), ("always_strong", target2)):
        for eps in (0.2, 0.0):
            errs: dict = {"ips": [], "snips": [], "dr": []}
            for k in range(reps):
                rng = random.Random(seed * 1000 + k)
                d = log(n, eps, rng)
                if eps == 0:
                    d = [(t, a, max(p, 1e-9), r) for t, a, p, r in d]
                for m, v in estimates(d, pi, fitted(d)).items():
                    errs[m].append(v - true_value(pi))
            res[f"{name}|eps={eps}"] = {
                "truth": round(true_value(pi), 4),
                **{m: {"bias": round(sum(e) / len(e), 4),
                       "rmse": round((sum(x * x for x in e) / len(e)) ** .5, 4)}
                   for m, e in errs.items()}}
    return res
