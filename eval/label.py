"""Run every task once on each local model (temperature 0, fixed seed) and store outcome, usage
and latency. python -m eval.label  -> eval/data/labels.jsonl"""

import json
import time
import urllib.request
from pathlib import Path

from eval.tasks import F, check

MODELS = {"cheap": "qwen3:4b-instruct-2507-q4_K_M", "strong": "qwen2.5:7b"}
OUT = Path("eval/data/labels.jsonl")
SYS = "Trả lời ngắn gọn, chỉ đưa ra đáp án cuối cùng."


def ask(model, prompt):
    body = {"model": model, "stream": False, "messages": [{"role": "system", "content": SYS},
            {"role": "user", "content": prompt}],
            "options": {"temperature": 0, "seed": 7, "num_predict": 96}}
    t = time.perf_counter()
    r = json.load(urllib.request.urlopen(urllib.request.Request(
        "http://127.0.0.1:11434/api/chat", json.dumps(body).encode()), timeout=300))
    return r["message"]["content"], r.get("prompt_eval_count", 0), r.get("eval_count", 0), \
        time.perf_counter() - t


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = {(x["id"], x["model"]) for x in map(json.loads, OUT.open())} if OUT.exists() else set()
    with OUT.open("a") as f:
        for tier, model in MODELS.items():  # one model at a time: no swapping between models
            for it in F():
                if (it["id"], tier) in done:
                    continue
                out, tin, tout, sec = ask(model, it["prompt"])
                f.write(json.dumps({"id": it["id"], "model": tier, "output": out,
                                    "correct": check(it, out), "in": tin, "out": tout,
                                    "seconds": round(sec, 3)}, ensure_ascii=False) + "\n")
                f.flush()


if __name__ == "__main__":
    main()
