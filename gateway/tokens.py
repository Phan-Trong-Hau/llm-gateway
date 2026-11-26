"""Token estimation before a call.

`upper_bound` is a hard bound for byte-level BPE (each token covers at least one byte).
`Calibrated` is cheaper to hold money for, but can be low: its margin is measured offline
(bench/token_calibration.py) and the residual under-estimate rate is published.
"""

import json
import re
from pathlib import Path

PER_MESSAGE = 16  # role markers and template text
PER_REQUEST = 32
_PIECE = re.compile(r"[A-Za-z]+|\d|[^\W\d_]+|\s+|.", re.DOTALL)


def upper_bound(text: str) -> int:
    return len(text.encode())


def raw_estimate(text: str) -> float:
    n = 0.0
    for m in _PIECE.finditer(text):
        s = m.group()
        if s.isspace():
            n += 0 if s == " " else 1
        elif s.isascii() and s.isalpha():
            n += max(1.0, len(s) / 5)
        elif s.isalpha():
            n += max(1.0, len(s.encode()) / 3)
        else:
            n += 1
    return n


class Calibrated:
    def __init__(self, margin: float):
        self.margin = margin

    def __call__(self, text: str) -> int:
        return min(upper_bound(text), int(raw_estimate(text) * self.margin) + 1)


def load(path: str | Path, family: str):
    """Falls back to the hard bound for a family that was never calibrated."""
    try:
        return Calibrated(float(json.loads(Path(path).read_text())[family]["margin"]))
    except (OSError, KeyError, ValueError, TypeError):
        return upper_bound


def count_input(texts: list[str], n_messages: int, est=upper_bound) -> int:
    return sum(est(t) for t in texts) + PER_MESSAGE * n_messages + PER_REQUEST
