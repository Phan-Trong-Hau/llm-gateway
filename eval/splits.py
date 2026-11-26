"""Week 28: split by family, check near duplicates across splits, lock the held-out set.

The locked labels are only readable through open_locked(), which needs the frozen
pre-registration and appends every opening to eval/data/locked_access.jsonl."""

import hashlib
import json
import random
import time
from pathlib import Path

from eval.tasks import F

D = Path("eval/data")
PREREG = Path("eval/prereg.json")


def make() -> dict:
    fams = sorted({t["family"] for t in F()})
    random.Random(28).shuffle(fams)
    s = {"train": sorted(fams[:8]), "valid": sorted(fams[8:12]), "locked": sorted(fams[12:])}
    ids = sorted(t["id"] for t in F() if t["family"] in s["locked"])
    s["locked_ids_sha256"] = hashlib.sha256("\n".join(ids).encode()).hexdigest()
    return s


def grams(t, n=5):
    t = t.lower()
    return {t[i:i + n] for i in range(max(1, len(t) - n + 1))}


def near_dups(splits) -> dict:
    """Highest character 5-gram Jaccard between any two prompts of different splits."""
    by = {t["id"]: t for t in F()}
    side = {f: k for k in ("train", "valid", "locked") for f in splits[k]}
    worst = []
    items = list(by.values())
    g = {t["id"]: grams(t["prompt"]) for t in items}
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            if side[a["family"]] != side[b["family"]]:
                j = len(g[a["id"]] & g[b["id"]]) / len(g[a["id"]] | g[b["id"]])
                worst.append((round(j, 3), a["prompt"], b["prompt"]))
    worst.sort(reverse=True)
    return {"max_jaccard": worst[0][0], "pairs_over_0.5": sum(x[0] > .5 for x in worst),
            "top": worst[:3]}


def labels() -> dict:
    out: dict = {}
    for x in map(json.loads, (D / "labels.jsonl").open()):
        out.setdefault(x["id"], {})[x["model"]] = x
    return out


def rows(split: str, splits=None) -> list[dict]:
    """train/valid only. Joined task + both models' results (correctness recomputed)."""
    if split == "locked":
        raise PermissionError("use open_locked()")
    return _rows(split, splits)


def _rows(split, splits=None):
    from eval.tasks import check
    splits = splits or json.loads((D / "splits.json").read_text())
    lab = labels()
    out = []
    for t in F():
        if t["family"] in splits[split] and t["id"] in lab and len(lab[t["id"]]) == 2:
            r = {**t}
            for m, x in lab[t["id"]].items():
                r[m] = {**x, "correct": check(t, x["output"])}
            out.append(r)
    return out


def open_locked(reason: str) -> list[dict]:
    pre = json.loads(PREREG.read_text())
    body = {k: v for k, v in pre.items() if k != "sha256"}
    if hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() != pre["sha256"]:
        raise PermissionError("pre-registration changed after freezing")
    with (D / "locked_access.jsonl").open("a") as f:
        f.write(json.dumps({"at": time.strftime("%F %T"), "reason": reason}) + "\n")
    return _rows("locked")


if __name__ == "__main__":
    s = make()
    (D / "splits.json").write_text(json.dumps(s, indent=1) + "\n")
    print(json.dumps({**s, "near_duplicates": near_dups(s)}, ensure_ascii=False, indent=1))
