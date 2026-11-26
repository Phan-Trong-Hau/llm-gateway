"""Routers order the models that passed the hard filter. They never add a model back.

Features use only the request (nothing known after the call), see features()."""

import math
import re

FEATURES = ("len_chars", "n_digits", "n_numbers", "has_quote", "has_math_op", "has_list",
            "has_json", "asks_count", "asks_yesno", "non_ascii_ratio")


def features(text: str) -> dict[str, float]:
    t = text.lower()
    nums = re.findall(r"\d+(?:[.,]\d+)?", t)
    return {
        "len_chars": min(len(t), 2000) / 200,
        "n_digits": min(sum(c.isdigit() for c in t), 60) / 10,
        "n_numbers": min(len(nums), 20) / 5,
        "has_quote": float('"' in t),
        "has_math_op": float(bool(re.search(r"[×*/−+-]\s*\d|chia|nhân|%", t))),
        "has_list": float(t.count(",") >= 3),
        "has_json": float("json" in t),
        "asks_count": float(bool(re.search(r"bao nhiêu|mấy|đếm|count", t))),
        "asks_yesno": float(bool(re.search(r"có phải|không\?|hay không", t))),
        "non_ascii_ratio": sum(ord(c) > 127 for c in t) / max(1, len(t)),
    }


def prompt_text(messages: list[dict]) -> str:
    return "\n".join(m.get("content") or "" for m in messages if m["role"] == "user")


def p_hard(weights: dict, text: str) -> float:
    """Logistic model: probability that the cheap model answers wrongly."""
    f = features(text)
    z = weights.get("bias", 0.0) + sum(weights.get(k, 0.0) * v for k, v in f.items())
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def rules_hard(rules: list[dict], text: str) -> tuple[bool, str]:
    """rules: [{"feature": name, "op": ">=", "value": x}]; any match means hard."""
    f = features(text)
    for r in rules:
        v = f[r["feature"]]
        if (v >= r["value"]) if r["op"] == ">=" else (v <= r["value"]):
            return True, f'{r["feature"]}{r["op"]}{r["value"]}'
    return False, "no rule"


def order(router: dict, pool: list, text: str, explain: dict) -> list:
    """pool is sorted cheapest first. Hard requests put the strongest model first."""
    kind = router.get("kind", "cheapest")
    if kind == "cheapest" or len(pool) < 2:
        explain["router"] = {"kind": "cheapest"}
        return pool
    if kind == "rules":
        hard, why = rules_hard(router["rules"], text)
        explain["router"] = {"kind": "rules", "hard": hard, "why": why}
    else:
        p = p_hard(router["weights"], text)
        hard = p >= router["threshold"]
        explain["router"] = {"kind": "logistic", "p_hard": round(p, 4),
                             "threshold": router["threshold"], "hard": hard}
    if not hard:
        return pool
    strong = max(pool, key=lambda m: m.quality)
    return [strong, *(m for m in pool if m is not strong)]
