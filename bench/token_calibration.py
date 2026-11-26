"""Calibrate the token estimator against Ollama's real prompt_eval_count.

Half of the texts (seeded) choose the margin, the other half measures it. Text is wrapped in one
user message; template overhead is measured with an empty-ish prompt and subtracted."""

import json
import random
import urllib.request
from pathlib import Path

from bench.pii.data import make
from bench.semantic.data import G
from gateway.tokens import raw_estimate, upper_bound

MODEL = "qwen3:4b-instruct-2507-q4_K_M"


def count(text):
    r = urllib.request.urlopen(urllib.request.Request(
        "http://127.0.0.1:11434/api/chat", json.dumps({
            "model": MODEL, "stream": False, "messages": [{"role": "user", "content": text}],
            "options": {"num_predict": 1, "temperature": 0, "num_ctx": 4096}}).encode()),
        timeout=180)
    return json.load(r)["prompt_eval_count"]


def corpus(rng):
    vi = [t for t, _, _ in make("train", 60, 3)] + [" ".join(q) for _, _, q in G]
    out = [("vi", " ".join(rng.sample(vi, rng.randrange(3, 12)))) for _ in range(40)]
    code = [x for p in sorted(Path("gateway").rglob("*.py")) if len(x := p.read_text()) > 500]
    for _ in range(25):
        c = rng.choice(code)
        i = rng.randrange(max(1, len(c) - 1200))
        out.append(("code", c[i:i + rng.randrange(200, 1200)]))
    en = Path("docs").joinpath("SPEC.md").read_text()
    for _ in range(15):
        i = rng.randrange(len(en) - 900)
        out.append(("mixed_md", en[i:i + 800]))
    for _ in range(20):
        out.append(("random", "".join(rng.choice("0123456789abcdefXYZ!@#$%^&*()") for _ in range(
            rng.randrange(100, 500)))))
    rng.shuffle(out)
    return out


def main():
    rng = random.Random(11)
    data = corpus(rng)
    base = count("a") - 1
    rows = [(k, t, count(t) - base) for k, t in data]
    half = len(rows) // 2
    cal, held = rows[:half], rows[half:]
    margin = round(max(n / raw_estimate(t) for _, t, n in cal) * 1.05, 3)

    def stats(rs):
        e = [(int(raw_estimate(t) * margin) + 1) / n for _, t, n in rs]
        return {"n": len(rs), "under_estimates": sum(x < 1 for x in e),
                "worst_ratio": round(min(e), 3), "median_ratio": round(sorted(e)[len(e) // 2], 3),
                "byte_bound_median_ratio": round(sorted(
                    upper_bound(t) / n for _, t, n in rs)[len(rs) // 2], 3),
                "byte_bound_under": sum(upper_bound(t) < n for _, t, n in rs)}
    res = {"qwen": {"margin": margin, "model": MODEL, "template_overhead": base}}
    Path("gateway/token_margin.json").write_text(json.dumps(res, indent=1) + "\n")
    out = {**res["qwen"], "calibration": stats(cal), "held_out": stats(held), "held_by_kind": {
        k: stats([r for r in held if r[0] == k]) for k in ("vi", "code", "mixed_md", "random")}}
    Path("bench/results/tokens.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
