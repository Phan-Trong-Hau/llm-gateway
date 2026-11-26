"""Deterministic provider behaviour. Same scenario, seed and request body: same bytes.

Scenario string (model name or scenario file): "ttft=50;n=20;itl=5;p_429=0.1;cut=3;seed=7".
Times are milliseconds. Failure keys:
  status=503 | retry_after=2 | hang=1 (before headers) | hang_at=k (mid-stream)
  cut=k (drop the connection after k tokens) | badjson=k | badframe=1 | empty=1
  nousage=1 | badusage=1 | nofinish=1 | p_429, p_503, p_hang, p_cut, p_empty (probabilities)
  bytes=k (write in k-byte pieces, splitting UTF-8 and frames) | cap=k (concurrent requests)
"""

import hashlib
import json
import random

VOCAB = ("xin", "chào", "đây", "là", "câu", "trả", "lời", "giả", "lập", "của", "nhà", "cung",
         "cấp", "kiểm", "thử", "cổng", "một", "hai", "ba", "😀")
NUM = {"ttft", "n", "itl", "status", "retry_after", "hang", "hang_at", "cut", "badjson",
       "badframe", "empty", "nousage", "badusage", "nofinish", "bytes", "cap", "seed", "jitter",
       "p_429", "p_503", "p_hang", "p_cut", "p_empty"}


def parse(spec: str) -> dict:
    out: dict = {}
    for part in filter(None, spec.removeprefix("fake:").split(";")):
        k, _, v = part.partition("=")
        if k not in NUM:
            raise ValueError(f"unknown key {k}")
        out[k] = float(v) if "." in v else int(v)
    return out


def plan(sc: dict, body: bytes) -> dict:
    """Resolve randomness for one request. A request is identified by its body."""
    rng = random.Random(f"{sc.get('seed', 0)}:{hashlib.sha256(body).hexdigest()}")
    p = {**sc}
    u = rng.random()
    for k, set_to in (("p_429", {"status": 429}), ("p_503", {"status": 503}),
                      ("p_hang", {"hang": 1}), ("p_cut", {"cut": 2}), ("p_empty", {"empty": 1})):
        if u < sc.get(k, 0):
            p.update(set_to)
            break
        u -= sc.get(k, 0)
    n = p.get("n", 16)
    words = [rng.choice(VOCAB) for _ in range(n)]
    p["tokens"] = [w if i == 0 else " " + w for i, w in enumerate(words)]
    j = p.get("jitter", 0)
    p["delays"] = [max(0.0, rng.gauss(p.get("itl", 0), j) if j else p.get("itl", 0)) / 1000
                   for _ in range(n)]
    return p


def frames(p: dict, body: bytes) -> list[tuple[float, bytes]]:
    """(delay before, bytes) pairs; b'' marks an abrupt connection loss."""
    out: list[tuple[float, bytes]] = []
    eol = b"\r\n\r\n" if p.get("badframe") else b"\n\n"

    def ev(d):
        return b"data: " + json.dumps(d, ensure_ascii=False).encode() + eol
    base = {"id": "fake", "object": "chat.completion.chunk", "created": 0, "model": "fake"}
    if p.get("badframe"):
        out.append((0, b": comment\r\nevent: x\r\n\r\n"))
    if not p.get("empty"):
        for i, t in enumerate(p["tokens"]):
            if p.get("cut") is not None and i >= p["cut"]:
                return [*out, (0, b"")]
            if p.get("badjson") is not None and i >= p["badjson"]:
                return [*out, (0, b"data: {broken" + eol)]
            wait = p["delays"][i] if i else p.get("ttft", 0) / 1000
            if p.get("hang_at") is not None and i >= p["hang_at"]:
                wait = 3600
            out.append((wait, ev({**base, "choices": [
                {"index": 0, "delta": {"content": t}, "finish_reason": None}]})))
        if not p.get("nofinish"):
            out.append((0, ev({**base, "choices": [
                {"index": 0, "delta": {}, "finish_reason": "stop"}]})))
    if not p.get("nousage"):
        text = json.loads(body).get("messages", [])
        tin = sum(len(str(m.get("content") or "")) // 4 + 4 for m in text)
        tout = 0 if p.get("empty") else len(p["tokens"])
        if p.get("badusage"):
            tin, tout = 10**9, -5
        out.append((0, ev({**base, "choices": [], "usage": {
            "prompt_tokens": tin, "completion_tokens": tout, "total_tokens": tin + tout}})))
    if not p.get("nofinish"):
        out.append((0, b"data: [DONE]" + eol))
    k = p.get("bytes")
    if k:
        small = []
        for wait, b in out:
            for i in range(0, len(b), k):
                small.append((wait if i == 0 else 0, b[i:i + k]))
        out = small
    return out
