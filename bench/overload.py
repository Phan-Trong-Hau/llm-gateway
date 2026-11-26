"""Real processes: goodput at 0.5x..2x of provider capacity, with and without control, and what a
noisy tenant does to a quiet one. Goodput counts answers finished within 2 s of schedule."""

import json
import sys

from bench.load import go
from bench.stack import stack

SC = "ttft=100;n=4;itl=2;cap=8"  # eight slots of about 0.11 s: near 70 requests/s
ON = {"scheduler": {"max_queue": 200, "per_tenant": 100, "max_wait": 1.5},
      "adaptive": {"initial": 16, "low": 4, "high": 64}}
OFF = {"scheduler": {"max_queue": 100_000, "per_tenant": 100_000, "max_wait": 1000},
       "adaptive": {"initial": 100_000, "low": 100_000, "high": 100_000}}
MODEL = {"bulkhead": 5000, "ttft_timeout": 60}


def main():
    out = {"scenario": SC}
    for name, cfg in (("controlled", ON), ("naive", OFF)):
        with stack(scenarios={0: SC}, config=cfg, model_kw=MODEL) as s:
            for r in (35, 70, 140):
                res = go(9200, {"t": (s.keys["t"], 1)}, r, 8, 1, timeout=2.0)
                out.setdefault(name, {})[str(r)] = res["t"]
                print(name, r, res["t"], flush=True)
    for name, mix, rate in (("quiet alone", {"q": 1}, 7), ("with noisy", {"q": 7, "n": 140}, 147)):
        with stack(scenarios={0: SC}, config=ON, model_kw=MODEL,
                   tenants={"q": {}, "n": {}}) as s:
            res = go(9200, {k: (s.keys[k], v) for k, v in mix.items()}, rate, 12, 1, timeout=4)
            out[name] = {k: res[k] for k in mix}
            print(name, out[name], flush=True)
    json.dump(out, open("bench/results/overload.json", "w"), indent=1)


if __name__ == "__main__":
    sys.exit(main())
