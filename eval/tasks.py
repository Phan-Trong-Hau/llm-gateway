"""AUTHOR-WRITTEN routing tasks with automatic checks. Not RouterBench, not real traffic.

Each family is a template; items of one family never cross splits (week 28)."""

import random
import re
import unicodedata

WORDS = ["con mèo", "bầu trời", "ngân hàng", "hoa sen", "máy tính", "trường học", "dòng sông",
         "quả xoài", "điện thoại", "cây bút", "bánh mì", "xe đạp"]
CAPITALS = [("Pháp", "Paris"), ("Nhật Bản", "Tokyo"), ("Ai Cập", "Cairo"), ("Úc", "Canberra"),
            ("Canada", "Ottawa"), ("Brazil", "Brasília"), ("Thổ Nhĩ Kỳ", "Ankara"),
            ("Kenya", "Nairobi"), ("Peru", "Lima"), ("Na Uy", "Oslo"), ("Hàn Quốc", "Seoul"),
            ("Ý", "Rome")]
DAYS = ["thứ hai", "thứ ba", "thứ tư", "thứ năm", "thứ sáu", "thứ bảy", "chủ nhật"]


def fam(name, n, fn):
    return [(name, *fn(random.Random(f"{name}:{i}"))) for i in range(n)]


def F():
    out = []
    out += fam("add", 10, lambda r: (lambda a, b: (f"Tính {a} + {b}.", str(a + b), "num"))(
        r.randrange(10, 99), r.randrange(10, 99)))
    out += fam("mul_big", 10, lambda r: (lambda a, b: (f"Tính {a} × {b}.", str(a * b), "num"))(
        r.randrange(101, 999), r.randrange(101, 999)))
    out += fam("expr", 10, lambda r: (lambda a, b, c, d: (
        f"Tính ({a} × {b} − {c}) chia lấy dư cho {d}.", str((a * b - c) % d), "num"))(
        r.randrange(12, 60), r.randrange(12, 60), r.randrange(1, 300), r.randrange(7, 23)))
    out += fam("count_char", 10, lambda r: (lambda s, ch: (
        f"Trong chuỗi \"{s}\" có bao nhiêu chữ \"{ch}\"?", str(s.count(ch)), "num"))(
        "".join(r.choice("abrn") for _ in range(r.randrange(12, 20))), r.choice("abrn")))
    out += fam("sort", 10, lambda r: (lambda xs: (
        "Sắp xếp tăng dần, trả lời các số cách nhau bởi dấu phẩy: " + ", ".join(map(str, xs)),
        ",".join(map(str, sorted(xs))), "list"))(r.sample(range(1, 200), r.randrange(5, 9))))
    out += fam("reverse", 10, lambda r: (lambda w: (
        f"Viết ngược từ tiếng Anh \"{w}\" (chỉ trả lời từ đó).", w[::-1], "str"))(
        r.choice(["planet", "gateway", "network", "lantern", "harvest", "kitchen", "monitor",
                  "garden", "silver", "thunder"]) + r.choice(["", "s"])))
    out += fam("weekday", 10, lambda r: (lambda d, n: (
        f"Hôm nay là {DAYS[d]}. Sau {n} ngày nữa là thứ mấy?", DAYS[(d + n) % 7], "str"))(
        r.randrange(7), r.randrange(3, 60)))
    out += fam("compare_dec", 10, lambda r: (lambda a, b: (
        f"Số nào lớn hơn: {a} hay {b}? Chỉ trả lời số đó.", max(a, b, key=float), "str"))(
        *(lambda x: (f"{x}.{r.randrange(1, 9)}", f"{x}.{r.randrange(10, 99)}"))(
            r.randrange(1, 20))))
    out += fam("unit", 10, lambda r: (lambda k: (
        f"{k} km bằng bao nhiêu mét?", str(int(k * 1000)), "num"))(r.randrange(2, 90) / 4))
    out += fam("apples", 10, lambda r: (lambda a, b, c: (
        f"An có {a} quả táo, cho Bình {b} quả rồi mua thêm {c} quả. An còn bao nhiêu quả?",
        str(a - b + c), "num"))(r.randrange(20, 60), r.randrange(1, 19), r.randrange(1, 30)))
    out += fam("capital", 10, lambda r: (lambda p: (
        f"Thủ đô của {p[0]} là gì? Chỉ trả lời tên thành phố.", p[1], "str"))(
        r.choice(CAPITALS)))
    out += fam("last_letters", 10, lambda r: (lambda ws: (
        "Ghép chữ cái cuối của các từ tiếng Anh sau: " + " ".join(ws), "".join(w[-1] for w in ws),
        "str"))(r.sample(["apple", "river", "cloud", "stone", "music", "light", "dream",
                          "table", "mouse", "chair"], r.randrange(3, 6))))
    out += fam("json", 10, lambda r: (lambda n, a: (
        f"Trích xuất thành JSON có khoá name và age: \"{n} năm nay {a} tuổi\". Chỉ trả JSON.",
        f'{{"name":"{n}","age":{a}}}', "json"))(r.choice(["Lan", "Minh", "Hoa", "Tuấn"]),
                                               r.randrange(18, 80)))
    out += fam("percent", 10, lambda r: (lambda p, x: (
        f"{p}% của {x} là bao nhiêu?", str(p * x // 100), "num"))(
        r.choice([10, 20, 25, 50, 75]), r.randrange(4, 80) * 4))
    out += fam("syllables", 10, lambda r: (lambda ws: (
        "Câu sau có bao nhiêu tiếng (từ đơn): \"" + " ".join(ws) + "\"?",
        str(sum(len(w.split()) for w in ws)), "num"))(r.sample(WORDS, r.randrange(3, 6))))
    out += fam("prime", 10, lambda r: (lambda n: (
        f"{n} có phải số nguyên tố không? Trả lời có hoặc không.",
        "có" if n > 1 and all(n % k for k in range(2, int(n ** .5) + 1)) else "không", "str"))(
        r.randrange(101, 400)))
    return [{"id": f"{f}-{i}", "family": f, "prompt": p, "answer": a, "kind": k}
            for i, (f, p, a, k) in enumerate(out)]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).strip().lower()
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.DOTALL)
    return re.sub(r"[\s\"'`*.。]+$|^[\s\"'`*]+", "", s)


def check(item: dict, out: str) -> bool:
    k, a, o = item["kind"], item["answer"], norm(out)
    if k == "num":
        nums = re.findall(r"-?\d[\d.,]*", o.replace(" ", ""))
        return bool(nums) and re.sub(r"[.,]", "", nums[-1]) == a
    if k == "list":
        return re.findall(r"\d+", o) == a.split(",")
    if k == "json":
        import json
        m = re.search(r"\{.*\}", o, re.DOTALL)
        try:
            return m is not None and json.loads(m.group()) == json.loads(a.lower())
        except ValueError:
            return False
    a = a.lower()
    lines = [x.strip(" .*:") for x in o.split("\n") if x.strip()]
    if item["family"] == "prime":  # yes/no: the first or the final word decides
        first = re.split(r"[\s,.]", o, maxsplit=1)[0]
        return first == a or (bool(lines) and re.split(r"[\s,.]", lines[-1])[0] == a)
    return o == a or bool(lines) and (lines[0] == a or lines[-1] == a
                                      or lines[-1].endswith(" " + a)
                                      or re.sub(r"\*", "", lines[-1]).endswith(a))
