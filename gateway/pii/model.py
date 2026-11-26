"""Averaged perceptron tagger for NAME and ADDRESS, pure Python, trained on synthetic text only."""

import json
import random
import re
from collections import defaultdict
from pathlib import Path

WORD = re.compile(r"\w+(?:[./-]\w+)*|[^\w\s]")
WEIGHTS = Path(__file__).with_name("weights.json")
TAGS = ("O", "B-NAME", "I-NAME", "B-ADDRESS", "I-ADDRESS")


def tokenize(text: str) -> list[tuple[str, int, int]]:
    return [(m.group(), m.start(), m.end()) for m in WORD.finditer(text)]


def shape(w: str) -> str:
    return "d" if w.isdigit() else "T" if w.istitle() else "U" if w.isupper() else \
        "m" if any(c.isdigit() for c in w) else "l" if w.isalpha() else "p"


def features(ws: list[str], sh: list[str], i: int, p1: str, p2: str) -> list[str]:
    def w(k):
        return ws[i + k] if 0 <= i + k < len(ws) else "<>"

    def s(k):
        return sh[i + k] if 0 <= i + k < len(sh) else "-"
    return [f"w0={w(0)}", f"w-1={w(-1)}", f"w+1={w(1)}", f"w-2={w(-2)}", f"s={s(-1)}{s(0)}{s(1)}",
            f"s0={s(0)}", f"s3={s(-2)}{s(-1)}{s(0)}{s(1)}{s(2)}", f"p1={p1}", f"p2={p2}{p1}",
            f"p1s={p1}{s(0)}", f"p1w={p1}{w(0)}", f"p1w-1={p1}{w(-1)}", f"p1s+1={p1}{s(0)}{s(1)}"]


class Tagger:
    def __init__(self, weights: dict[str, dict[str, float]]):
        self.w = weights

    @classmethod
    def load(cls, path=WEIGHTS):
        return cls(json.loads(Path(path).read_text())["weights"])

    def predict(self, feats, prev: str) -> str:
        score: dict[str, float] = defaultdict(float)
        for f in feats:
            for t, v in self.w.get(f, {}).items():
                score[t] += v
        best, top = "O", score.get("O", 0.0)
        for t in TAGS[1:]:
            if t[0] == "I" and prev[2:] != t[2:]:
                continue
            if score.get(t, 0.0) > top:
                best, top = t, score[t]
        return best

    def tag(self, words: list[str]) -> list[str]:
        low, sh, out = [x.lower() for x in words], [shape(x) for x in words], []
        p1 = p2 = "O"
        for i in range(len(words)):
            t = self.predict(features(low, sh, i, p1, p2), p1)
            out.append(t)
            p1, p2 = t, p1
        return out

    def find(self, text: str) -> list[tuple[int, int, str]]:
        toks = tokenize(text)
        return spans(toks, self.tag([t[0] for t in toks]))


def spans(toks, tags) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    for (_, s, e), t in zip(toks, tags, strict=True):
        if t == "O":
            continue
        if t[0] == "I" and out and out[-1][2] == t[2:]:
            out[-1] = (out[-1][0], e, t[2:])
        else:
            out.append((s, e, t[2:]))
    return out


def train(data: list[tuple[list[str], list[str]]], epochs: int, seed: int) -> Tagger:
    w: dict = defaultdict(lambda: defaultdict(float))
    total: dict = defaultdict(lambda: defaultdict(float))
    stamp: dict = defaultdict(lambda: defaultdict(int))
    n, rng, data, m = 0, random.Random(seed), list(data), Tagger(w)

    def bump(f, t, v):
        total[f][t] += (n - stamp[f][t]) * w[f][t]
        stamp[f][t] = n
        w[f][t] += v
    for _ in range(epochs):
        rng.shuffle(data)
        for words, gold in data:
            low, sh = [x.lower() for x in words], [shape(x) for x in words]
            p1 = p2 = "O"
            for i, g in enumerate(gold):
                fs = features(low, sh, i, p1, p2)
                got = m.predict(fs, p1)
                n += 1
                if got != g:
                    for f in fs:
                        bump(f, g, 1.0)
                        bump(f, got, -1.0)
                p1, p2 = got, p1
    out: dict = {}
    for f, ts in w.items():
        row = {t: round((total[f][t] + (n - stamp[f][t]) * v) / n, 3) for t, v in ts.items()}
        row = {t: v for t, v in row.items() if v}
        if row:
            out[f] = row
    return Tagger(out)
