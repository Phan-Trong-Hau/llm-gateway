"""python -m bench.pii.run train | valid | lock | test | ollama

Order: train, look at valid only, `lock` freezes test hash + weights hash + targets, then `test`."""

import hashlib
import json
import random
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

from bench.pii.data import make
from gateway.pii import Detector
from gateway.pii.model import WEIGHTS, Tagger, tokenize, train

HERE = Path(__file__).parent
SEED = 20260101
SIZES = {"train": 6000, "valid": 700, "test": 1400}
LABELS = ("EMAIL", "PHONE", "CCCD", "CARD", "TAX", "BANK", "PASSPORT", "PLATE", "NAME", "ADDRESS")


def to_tags(text, spans):
    toks = tokenize(text)
    tags = []
    for _, s, e in toks:
        t = "O"
        for a, b, lab in spans:
            if lab in ("NAME", "ADDRESS") and s >= a and e <= b:
                t = ("B-" if s == a else "I-") + lab
        tags.append(t)
    return [t[0] for t in toks], tags


def covered(gold, pred):
    """Fraction of gold characters that some predicted span (any label) hides."""
    a, b, _ = gold
    return sum(any(p[0] <= i < p[1] for p in pred) for i in range(a, b)) / (b - a)


def score(data, find, boots=1000, seed=7):
    """Recall: a gold span counts only when every character is hidden, whatever the label.
    Precision by predicted label: overlap with any gold span. CI: bootstrap over templates."""
    rows = []  # (template, label, kind, ok)
    leak_c = total_c = 0
    for text, gold, ti in data:
        pred = find(text)
        for g in gold:
            c = covered(g, pred)
            rows.append((ti, g[2], "r", c == 1.0))
            leak_c += round((1 - c) * (g[1] - g[0]))
            total_c += g[1] - g[0]
        for p in pred:
            rows.append((ti, p[2], "p", any(p[0] < g[1] and g[0] < p[1] for g in gold)))
    by = defaultdict(list)
    for r in rows:
        by[r[0]].append(r)
    keys, rng = sorted(by), random.Random(seed)

    def ratio(rs, lab, kind):
        x = [r[3] for r in rs if (lab is None or r[1] == lab) and r[2] == kind]
        return (sum(x) / len(x), len(x)) if x else (None, 0)
    out = {}
    samples = [[r for k in rng.choices(keys, k=len(keys)) for r in by[k]] for _ in range(boots)]
    for lab in (*LABELS, None):
        d = {}
        for kind, name in (("r", "recall"), ("p", "precision")):
            v, n = ratio(rows, lab, kind)
            b = sorted(x for s in samples if (x := ratio(s, lab, kind)[0]) is not None)
            d[name] = None if v is None else {
                "value": round(v, 4), "n": n,
                "ci95": [round(b[int(.025 * len(b))], 4), round(b[int(.975 * len(b)) - 1], 4)]}
        out[lab or "ALL"] = d
    out["char_leak_rate"] = round(leak_c / total_c, 5) if total_c else None
    return out


def table(s):
    for lab, d in s.items():
        if isinstance(d, dict):
            print(f"{lab:9}", *(f"{k} {v['value']:.3f} {v['ci95']} n={v['n']}" if v else f"{k} -"
                                for k, v in d.items()))
    print("char_leak_rate", s["char_leak_rate"])


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main(cmd):
    if cmd == "train":
        data = [to_tags(t, s) for t, s, _ in make("train", SIZES["train"], SEED)]
        m = train(data, epochs=8, seed=SEED)
        WEIGHTS.write_text(json.dumps({"trained_on": "synthetic", "seed": SEED, "weights": m.w},
                                      ensure_ascii=False, separators=(",", ":")))
        print("features", len(m.w), "bytes", WEIGHTS.stat().st_size)
        return
    tagger = Tagger.load()
    if cmd == "valid":
        d = make("valid", SIZES["valid"], SEED)
        table(score(d, Detector(tagger).find, 200))
        return
    test = make("test", SIZES["test"], SEED)
    frozen = {"test_sha256": sha(json.dumps(test, ensure_ascii=False).encode()),
              "weights_sha256": sha(WEIGHTS.read_bytes()),
              "rules_sha256": sha(Path("gateway/pii/rules.py").read_bytes()),
              "target_recall_each_type": 0.95, "seed": SEED}
    lock = HERE / "test.lock"
    if cmd == "lock":
        if lock.exists():
            raise SystemExit("already locked: make a new test set instead")
        lock.write_text(json.dumps(frozen, indent=1) + "\n")
        return
    if json.loads(lock.read_text()) != frozen:
        raise SystemExit("test set, rules or weights changed after the lock")
    with open(HERE / "open_log.jsonl", "a") as f:
        f.write(json.dumps({"at": time.strftime("%F %T"), "cmd": cmd}) + "\n")
    if cmd == "test":
        t = time.perf_counter()
        full = score(test, Detector(tagger).find)
        ms = 1000 * (time.perf_counter() - t)
        t = time.perf_counter()
        for x, _, _ in test:
            Detector(tagger).find(x)
        ms = 1000 * (time.perf_counter() - t) / len(test)
        rules = score(test, Detector(None).find)
        print("== rules only")
        table(rules)
        print("== rules + perceptron", f"({ms:.3f} ms per sentence)")
        table(full)
        (HERE.parent / "results" / "pii.json").write_text(json.dumps(
            {"data": "synthetic", **frozen, "ms_per_sentence": ms, "rules": rules,
             "rules_plus_model": full}, indent=1))
    elif cmd == "ollama":
        ollama(test)


def ollama(test, n=84, model="qwen3:4b-instruct-2507-q4_K_M"):
    """Comparison only: an LLM asked to copy out names and addresses. First n test items."""
    sub = test[:n]
    schema = {"type": "object", "properties": {k: {"type": "array", "items": {"type": "string"}}
                                               for k in ("names", "addresses")},
              "required": ["names", "addresses"]}
    secs, bad, cache = [], 0, {}
    for text, _, _ in sub:
        req = {"model": model, "stream": False, "format": schema,
               "options": {"temperature": 0, "seed": 1, "num_predict": 200, "num_ctx": 1024},
               "messages": [{"role": "system", "content": "Trích nguyên văn mọi tên người và địa "
                             "chỉ cụ thể trong câu. Không có thì trả mảng rỗng."},
                            {"role": "user", "content": text}]}
        t = time.perf_counter()
        r = urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:11434/api/chat", json.dumps(req).encode()), timeout=120)
        out = json.load(r)["message"]["content"]
        secs.append(time.perf_counter() - t)
        spans = []
        try:
            d = json.loads(out)
            for k, lab in (("names", "NAME"), ("addresses", "ADDRESS")):
                for s in d[k]:
                    i = text.find(s) if s else -1
                    if i >= 0:
                        spans.append((i, i + len(s), lab))
        except (ValueError, KeyError, TypeError):
            bad += 1
        cache[text] = spans
    tagger = Tagger.load()
    na = [(t, [g for g in s if g[2] in ("NAME", "ADDRESS")], ti) for t, s, ti in sub]
    res = {"model": model, "n": n, "bad_json": bad,
           "seconds_p50": sorted(secs)[n // 2], "seconds_p95": sorted(secs)[int(.95 * n)],
           "llm": score(na, cache.__getitem__), "perceptron_same_items": score(na, tagger.find)}
    for k in ("llm", "perceptron_same_items"):
        print("==", k)
        table(res[k])
    print({k: res[k] for k in ("seconds_p50", "seconds_p95", "bad_json")})
    (HERE.parent / "results" / "pii_ollama.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
