"""PII detection and per-request tokenisation. The mapping lives in one object per request,
is never logged or stored, and is cleared when the request ends."""

import json
import re

from gateway.pii import rules
from gateway.pii.model import WEIGHTS, Tagger

PLACEHOLDER = re.compile(r"\[(EMAIL|PHONE|CCCD|CARD|TAX|BANK|PASSPORT|PLATE|NAME|ADDRESS)"
                         r"(?:_(\d{1,6}))?\]")


class Detector:
    """Rules, plus the name/address model when its weights exist. Any exception here must make
    the caller refuse external providers (fail closed)."""

    def __init__(self, tagger: Tagger | None = None):
        self.tagger = tagger

    @classmethod
    def default(cls):
        return cls(Tagger.load() if WEIGHTS.exists() else None)

    def find(self, text: str) -> list[tuple[int, int, str]]:
        out = rules.find(text)
        if self.tagger:
            for s in self.tagger.find(text):
                if all(s[1] <= o[0] or s[0] >= o[1] for o in out):
                    out.append(s)
        return sorted(out)


def mask(text: str) -> str:
    return rules.replace(text, rules.find(text), lambda label, _: f"[{label}]")


class Vault:
    def __init__(self, detector: Detector):
        self.detector, self.fwd, self.rev = detector, {}, {}
        self.n = 0

    def mask(self, text: str) -> str:
        if not text:
            return text
        for m in PLACEHOLDER.finditer(text):  # literals typed by the user must not collide
            self.n = max(self.n, int(m.group(2) or 0))
        return rules.replace(text, self.detector.find(text), self._sub)

    def _sub(self, label, value):
        k = (label, value)
        if k not in self.fwd:
            self.n += 1
            self.fwd[k] = f"[{label}_{self.n}]"
            self.rev[self.fwd[k]] = value
        return self.fwd[k]

    def mask_tree(self, x):
        """Strings inside tool definitions, schemas and tool-call arguments."""
        if isinstance(x, str):
            return self.mask(x)
        if isinstance(x, list):
            return [self.mask_tree(v) for v in x]
        if isinstance(x, dict):
            return {k: (v if k in ("name", "type", "id") else self.mask_tree(v))
                    for k, v in x.items()}
        return x

    def render(self, token: str, label: str, restore: bool, as_json: bool) -> str:
        if token not in self.rev:
            return token
        if not restore:
            return f"[{label}]"
        v = self.rev[token]
        return json.dumps(v, ensure_ascii=False)[1:-1] if as_json else v

    def clear(self):
        self.fwd.clear()
        self.rev.clear()


class Restorer:
    """Streaming: turns placeholders back into values (with permission) or plain labels. Holds
    back only an unfinished '[...' tail, so a placeholder cut anywhere is still recognised."""

    MAX = 20

    def __init__(self, vault: Vault, restore: bool, as_json: bool = False):
        self.v, self.restore, self.as_json, self.buf = vault, restore, as_json, ""

    def feed(self, s: str, final: bool = False) -> str:
        self.buf += s
        cut = len(self.buf)
        if not final:
            i = self.buf.rfind("[")
            if i >= 0 and "]" not in self.buf[i:] and len(self.buf) - i <= self.MAX:
                cut = i
        out, self.buf = self.buf[:cut], self.buf[cut:]
        return PLACEHOLDER.sub(lambda m: self.v.render(m.group(), m.group(1), self.restore,
                                                       self.as_json), out)


class StreamRedactor:
    """Masks PII the model itself produces, across chunk boundaries. Text is released up to a
    whitespace that follows a word without digits (or a comma or newline): no rule can match across such a point."""

    LEFT = 64       # already released text kept only as context for context rules
    BREAK = frozenset(",;:!?)]}")
    MAX_HOLD = 1000  # longer than any rule can match

    def __init__(self):
        self.left, self.buf = "", ""

    def _cut(self) -> int:
        b, i = self.buf, len(self.buf)
        while i > 0:
            if b[i - 1].isspace():
                j = i - 1
                while j > 0 and b[j - 1].isspace():
                    j -= 1
                k = j
                while k > 0 and not b[k - 1].isspace():
                    k -= 1
                whole = k > 0 or self.left == "" or self.left[-1].isspace()
                # no rule crosses a newline, or a comma-like mark followed by a space
                if "\n" in b[j:i] or (whole and (not any(c.isdigit() for c in b[k:j])
                                                 or b[j - 1:j] in self.BREAK)):
                    return i
                i = k
            else:
                i -= 1
        return 0

    def feed(self, s: str, final: bool = False) -> str:
        self.buf += s
        cut = len(self.buf) if final else self._cut()
        full = self.left + self.buf
        base = len(self.left)
        spans = [x for x in rules.find(full) if x[0] >= base]
        if not cut and len(self.buf) > self.MAX_HOLD:
            cut = len(self.buf) - self.MAX_HOLD // 2
            for a, b, _ in spans:
                if a < base + cut < b:
                    cut = a - base
        if not cut:
            return ""
        end = base + cut
        out = rules.replace(full[:end], [x for x in spans if x[1] <= end],
                            lambda label, _: f"[{label}]")[base:]
        self.left, self.buf = full[:end][-self.LEFT:], self.buf[cut:]
        return out


class DenyList:
    """Operator-listed secrets (e.g. a canary in a system prompt) never leave verbatim, even
    split across chunks. Spelled-out or transformed forms are NOT caught (see security/)."""

    def __init__(self, words: list[str]):
        self.words = [w for w in words if w]
        self.keep = max((len(w) for w in self.words), default=1) - 1
        self.buf = ""

    def feed(self, s: str, final: bool = False) -> str:
        if not self.words:
            return s
        self.buf += s
        for w in self.words:
            self.buf = self.buf.replace(w, "[REDACTED]")
        cut = len(self.buf) if final else max(0, len(self.buf) - self.keep)
        out, self.buf = self.buf[:cut], self.buf[cut:]
        return out
