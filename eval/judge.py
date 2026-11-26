"""Week 30: pairwise LLM judge on TRAIN items, checked against the automatic check (not against
humans: agreement with human raters is NOT DONE). The judge (qwen3-4b) is the same model as the
'cheap' candidate, a known self-preference risk; the result is reported, not trusted."""

import json
import random
import urllib.request

from eval.splits import rows

JUDGE = "qwen3:4b-instruct-2507-q4_K_M"


def ask(q, a1, a2):
    prompt = (f"Câu hỏi: {q}\n\nTrả lời 1:\n{a1}\n\nTrả lời 2:\n{a2}\n\n"
              "Trả lời nào đúng hơn? Chỉ trả JSON {\"better\": 1} hoặc {\"better\": 2}.")
    body = {"model": JUDGE, "stream": False, "format": "json", "options": {"temperature": 0,
            "seed": 3}, "messages": [{"role": "user", "content": prompt}]}
    r = json.load(urllib.request.urlopen(urllib.request.Request(
        "http://127.0.0.1:11434/api/chat", json.dumps(body).encode()), timeout=180))
    try:
        return int(json.loads(r["message"]["content"])["better"])
    except (ValueError, KeyError, TypeError):
        return 0


def kappa(a, b):
    n = len(a)
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pe = sum((a.count(k) / n) * (b.count(k) / n) for k in set(a) | set(b))
    return round((po - pe) / (1 - pe), 3) if pe < 1 else None


def main():
    pairs = [x for x in rows("train") if x["cheap"]["correct"] != x["strong"]["correct"]]
    random.Random(30).shuffle(pairs)
    res = []
    for x in pairs[:30]:
        c, s = x["cheap"]["output"], x["strong"]["output"]
        first = ask(x["prompt"], c, s)  # cheap shown first
        second = ask(x["prompt"], s, c)  # swapped
        pick1 = {1: "cheap", 2: "strong"}.get(first, "none")
        pick2 = {1: "strong", 2: "cheap"}.get(second, "none")
        truth = "cheap" if x["cheap"]["correct"] else "strong"
        res.append({"id": x["id"], "truth": truth, "pick_cheap_first": pick1,
                    "pick_swapped": pick2, "cheap_len": len(c), "strong_len": len(s)})
    n = len(res)
    out = {"n_pairs": n, "judge": JUDGE, "rater": "automatic check, NOT humans",
           "consistent_under_swap": sum(r["pick_cheap_first"] == r["pick_swapped"]
                                        for r in res) / n,
           "agree_with_check_first_order": sum(r["pick_cheap_first"] == r["truth"]
                                               for r in res) / n,
           "agree_with_check_swapped": sum(r["pick_swapped"] == r["truth"] for r in res) / n,
           "picks_position_1": sum(r["pick_cheap_first"] == "cheap" for r in res)
           + sum(r["pick_swapped"] == "strong" for r in res),
           "picks_longer": sum((r["pick_cheap_first"] == "cheap") == (r["cheap_len"] >
                                                                      r["strong_len"])
                               for r in res) / n,
           "kappa_vs_check": kappa([r["pick_cheap_first"] for r in res],
                                   [r["truth"] for r in res]),
           "rows": res}
    json.dump(out, open("eval/data/judge.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}))


if __name__ == "__main__":
    main()
