"""Semantic cache, OFF by default. In memory, exact tenant/model/system/policy namespace, cosine
threshold per task class, and lexical guards (numbers, negation, time, entities)."""

import math
import re
import time
import unicodedata
from collections import OrderedDict

NEG = {"không", "chưa", "chẳng", "đừng", "cấm", "trừ", "ngoại", "not", "no", "never", "without",
       "except", "don't", "isn't", "can't", "thiếu", "ngừng", "hủy", "huỷ", "tắt", "bật", "mở",
       "đóng", "tăng", "giảm", "trước", "sau", "trong", "ngoài", "vào", "ra", "nhất", "ít",
       "nhiều", "lớn", "nhỏ", "cao", "thấp", "before", "after", "enable", "disable", "max", "min"}
TIME = {"hôm", "nay", "mai", "qua", "giờ", "bây", "hiện", "tuần", "tháng", "năm", "mới", "today",
        "now", "latest", "current", "tomorrow", "yesterday", "thời", "tỷ", "giá"}
WORD = re.compile(r"\w+(?:[.,]\d+)*")


def words(t: str) -> list[str]:
    return WORD.findall(unicodedata.normalize("NFC", t))


def volatile(t: str) -> bool:
    """Time-dependent question: never cache."""
    w = {x.lower() for x in words(t)}
    return len(w & {"nay", "mai", "giờ", "bây", "hiện", "today", "now", "latest", "current",
                    "tomorrow", "yesterday"}) > 0


def signature(t: str):
    ws = words(t)
    low = [w.lower() for w in ws]
    nums = tuple(sorted(w for w in low if any(c.isdigit() for c in w)))
    neg = tuple(sorted(w for w in low if w in NEG))
    when = tuple(sorted(w for w in low if w in TIME))
    ents = tuple(sorted(w.lower() for i, w in enumerate(ws)
                        if i and (w[0].isupper() or w.isupper())))
    return nums, neg, when, ents


def guarded(a: str, b: str) -> bool:
    """True when the lexical guards allow reuse."""
    return signature(a) == signature(b) and not volatile(a)


def cosine(a, b) -> float:
    d = sum(x * y for x, y in zip(a, b, strict=True))
    return d / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b)) or 1.0)


class SemanticCache:
    """thresholds: {task class: cosine}. A class without a threshold is never served."""

    def __init__(self, embed, thresholds: dict[str, float], ttl: float = 600,
                 per_ns: int = 500, max_ns: int = 1000, clock=time.monotonic):
        self.embed, self.th, self.ttl, self.per_ns, self.max_ns, self.clock = (
            embed, thresholds, ttl, per_ns, max_ns, clock)
        self.ns: OrderedDict[tuple, OrderedDict] = OrderedDict()

    def get(self, ns: tuple, task: str, text: str):
        th = self.th.get(task)
        if th is None or volatile(text):
            return None
        v, best = self.embed(text), (th, None)
        for old, (vec, at, value) in self.ns.get((*ns, task), {}).items():
            if self.clock() - at <= self.ttl and guarded(text, old):
                c = cosine(v, vec)
                if c >= best[0]:
                    best = (c, value)
        return best[1]

    def put(self, ns: tuple, task: str, text: str, value) -> None:
        if task not in self.th or volatile(text):
            return
        box = self.ns.setdefault((*ns, task), OrderedDict())
        box[text] = (self.embed(text), self.clock(), value)
        while len(box) > self.per_ns:
            box.popitem(last=False)
        while len(self.ns) > self.max_ns:
            self.ns.popitem(last=False)

    def erase_tenant(self, tenant: str) -> None:
        for k in [k for k in self.ns if k[0] == tenant]:
            del self.ns[k]
