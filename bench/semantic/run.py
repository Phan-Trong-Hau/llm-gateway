"""python -m bench.semantic.run calibrate | locked

calibrate: pick, per class, the lowest threshold with zero false hits among guarded pairs on the
calibration families (never under 0.80), then write frozen.json. locked: open the locked families (logged)."""

import hashlib
import json
import math
import sys
import time
from pathlib import Path

from bench.semantic.data import pairs
from gateway.cache.semantic import guarded

HERE = Path(__file__).parent
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def embedder(texts):
    from fastembed import TextEmbedding
    m = TextEmbedding(MODEL, cache_dir="data/models", threads=2)
    vs = [[float(x) for x in v] for v in m.embed(texts)]
    t = time.perf_counter()
    for q in texts[:50]:
        list(m.embed([q]))
    ms = (time.perf_counter() - t) * 1000 / min(50, len(texts))

    def unit(v):
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v]
    return {q: unit(v) for q, v in zip(texts, vs, strict=True)}, ms


def scored(locked):
    ps = pairs(locked)
    vec, ms = embedder(sorted({x for p in ps for x in p[:2]}))
    rows = [(c, same, sum(x * y for x, y in zip(vec[a], vec[b], strict=True)), guarded(a, b),
             a, b) for a, b, c, same, _, _ in ps]
    return rows, ms


def wilson_upper(k, n, z=1.96):
    if not n:
        return 1.0
    p = k / n
    return (p + z * z / 2 / n + z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n)) / (1 + z * z / n)


def report(rows, th, use_guard):
    out = {}
    for c in sorted({r[0] for r in rows}):
        rs = [r for r in rows if r[0] == c]
        hits = [r for r in rs if r[2] >= th[c] and (r[3] or not use_guard)]
        wrong = [r for r in hits if not r[1]]
        same = sum(r[1] for r in rs)
        out[c] = {"threshold": th[c], "hits": len(hits), "wrong": len(wrong),
                  "wrong_rate": round(len(wrong) / len(hits), 4) if hits else None,
                  "wrong_rate_upper95": round(wilson_upper(len(wrong), len(hits)), 4),
                  "recall_of_same_pairs": round((len(hits) - len(wrong)) / same, 4),
                  "same_pairs": same, "different_pairs": len(rs) - same,
                  "examples_wrong": [(r[4], r[5], round(r[2], 3)) for r in wrong][:5]}
    return out


def main(cmd):
    if cmd == "calibrate":
        rows, ms = scored(False)
        th = {}
        for c in sorted({r[0] for r in rows}):
            worst = max((r[2] for r in rows if r[0] == c and not r[1] and r[3]), default=0.8)
            th[c] = round(min(0.999, max(0.8, worst + 0.02)), 3)
        frozen = {"model": MODEL, "thresholds": th, "accept": "wrong_rate <= 0.01 per class",
                  "data_sha256": hashlib.sha256((HERE / "data.py").read_bytes()).hexdigest(),
                  "guard_sha256": hashlib.sha256(
                      Path("gateway/cache/semantic.py").read_bytes()).hexdigest()}
        if (HERE / "open_log.jsonl").exists():
            raise SystemExit("locked set was already opened; thresholds may not change")
        (HERE / "frozen.json").write_text(json.dumps(frozen, indent=1) + "\n")
        print(json.dumps({"ms": ms, "guard": report(rows, th, True),
                          "no_guard": report(rows, th, False)}, ensure_ascii=False, indent=1))
    else:
        f = json.loads((HERE / "frozen.json").read_text())
        for k, p in (("data_sha256", HERE / "data.py"),
                     ("guard_sha256", Path("gateway/cache/semantic.py"))):
            if f[k] != hashlib.sha256(p.read_bytes()).hexdigest():
                raise SystemExit(f"{p} changed after freezing")
        with open(HERE / "open_log.jsonl", "a") as log:
            log.write(json.dumps({"at": time.strftime("%F %T")}) + "\n")
        rows, ms = scored(True)
        res = {"data": "synthetic", **f, "embed_ms_per_query": round(ms, 2),
               "with_guard": report(rows, f["thresholds"], True),
               "without_guard": report(rows, f["thresholds"], False)}
        (HERE.parent / "results" / "semantic.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=1))
        print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
