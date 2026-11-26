"""Vietnamese PII rules with checksums. Names and addresses come from the model, not from here.

Every pattern has a bounded length and never starts or ends inside whitespace, which the
streaming redactor relies on."""

import re

_ND = r"(?<![\d.,])"  # do not start inside a number
PROVINCES = {f"{n:03d}" for n in (
    1, 2, 4, 6, 8, 10, 11, 12, 14, 15, 17, 19, 20, 22, 24, 25, 26, 27, 30, 31, 33, 34, 35, 36, 37,
    38, 40, 42, 44, 45, 46, 48, 49, 51, 52, 54, 56, 58, 60, 62, 64, 66, 67, 68, 70, 72, 74, 75, 77,
    79, 80, 82, 83, 84, 86, 87, 89, 91, 92, 93, 94, 95, 96)}

EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,4}")
PHONE = re.compile(r"(?<!\d)(?:\+?84|0)[ .-]?(?:[35789]\d(?:[ .-]?\d){7}|2\d(?:[ .-]?\d){8})(?!\d)")
CCCD = re.compile(r"(?<!\d)0\d{2}[ .]?[0-3]\d{2}[ .]?\d{6}(?!\d)")
CCCD_CTX = re.compile(r"(?i)\b(?:cccd|căn cước|cmnd|cmt|chứng minh)[^\d\n]{0,20}"
                      r"(\d{12}|\d{9})(?!\d)")
CARD = re.compile(_ND + r"[3-6]\d{3}(?:[ -]?\d{4}){2}[ -]?\d{1,7}(?!\d)")
TAX_CTX = re.compile(r"(?i)\b(?:mst|mã số thuế)[^\d\n]{0,20}(\d{10}(?:-\d{3})?)(?!\d)")
TAX_BRANCH = re.compile(r"(?<!\d)\d{10}-\d{3}(?!\d)")
BANK_CTX = re.compile(r"(?i)\b(?:stk|số tài khoản|tài khoản)[^\d\n]{0,20}(\d{6,19})(?!\d)")
PASSPORT = re.compile(r"(?<!\w)[BCEKNP]\d{7}(?!\w)")
PLATE = re.compile(r"(?<![\w.])[1-9]\d[A-Z][A-Z0-9]?[- ]?\d{3}\.?\d{2}(?![\w])")


def luhn(s: str) -> bool:
    d = [int(c) for c in s if c.isdigit()]
    t = sum(d[-1::-2]) + sum(sum(divmod(2 * x, 10)) for x in d[-2::-2])
    return len(d) >= 13 and t % 10 == 0


def tax_ok(s: str) -> bool:
    d = [int(c) for c in s[:10]]
    w = (31, 29, 23, 19, 17, 13, 7, 5, 3)
    return 10 - sum(a * b for a, b in zip(d[:9], w, strict=True)) % 11 == d[9]


def find(text: str) -> list[tuple[int, int, str]]:
    """Non-overlapping (start, end, label); earlier rules win overlaps."""
    c: list[tuple[int, int, str]] = []
    if "@" in text:
        c += [(m.start(), m.end(), "EMAIL") for m in EMAIL.finditer(text)]
    if any(ch.isdigit() for ch in text):
        for rx, label in ((CCCD_CTX, "CCCD"), (TAX_CTX, "TAX")):
            c += [(*m.span(1), label) for m in rx.finditer(text)]
        c += [(*m.span(), "CCCD") for m in CCCD.finditer(text)
              if m.group()[:3] in PROVINCES]
        c += [(*m.span(), "CARD") for m in CARD.finditer(text) if luhn(m.group())]
        c += [(*m.span(1), "BANK") for m in BANK_CTX.finditer(text)]
        c += [(*m.span(), "PHONE") for m in PHONE.finditer(text)]
        c += [(*m.span(), "TAX") for m in TAX_BRANCH.finditer(text) if tax_ok(m.group())]
        c += [(*m.span(), "PASSPORT") for m in PASSPORT.finditer(text)]
        c += [(*m.span(), "PLATE") for m in PLATE.finditer(text)]
    out: list[tuple[int, int, str]] = []
    for s in c:
        if all(s[1] <= o[0] or s[0] >= o[1] for o in out):
            out.append(s)
    return sorted(out)


def replace(text: str, spans, sub) -> str:
    parts, at = [], 0
    for s, e, label in spans:
        parts += [text[at:s], sub(label, text[s:e])]
        at = e
    return "".join([*parts, text[at:]])
