"""Week 13: stepped open-loop load, direct to the fake provider and through the gateway."""

import json
import platform
import sys
import time

from bench.load import go
from bench.stack import REDIS, stack

SC = "ttft=50;n=10;itl=5"


def main():
    redis = None if "--no-redis" in sys.argv else REDIS
    rates = [int(x) for x in sys.argv[1].split(",")] if len(sys.argv) > 1 and sys.argv[
        1][0].isdigit() else [25, 50, 100, 200, 300, 400, 500]
    workers = int(sys.argv[sys.argv.index("--workers") + 1]) if "--workers" in sys.argv else 1
    out = {"gateway_workers": workers, "python": platform.python_version(), "cpu": 8, "scenario": SC, "redis": bool(redis),
           "processes": f"{workers} gateway, 1 fake provider, 1 generator on one machine", "steps": []}
    with stack(redis=redis, scenarios={0: SC}, workers=workers) as s:
        for r in rates:
            direct = go(9210, {"t": ("x", 1)}, r, 10, 1)["t"]
            g = go(9200, {"t": (s.keys["t"], 1)}, r, 10, 1)
            via = g["t"]
            row = {"rate": r, "direct": direct, "gateway": via, "lag": g["generator_lag_ms"],
                   "rss_mb": s.rss_mb()}
            if via["ttft_ms"]:
                row["added_ttft_ms"] = {q: round(via["ttft_ms"][q] - direct["ttft_ms"][q], 2)
                                        for q in via["ttft_ms"]}
            print(json.dumps({k: row[k] for k in ("rate", "added_ttft_ms", "lag", "rss_mb")
                              if k in row} | {"codes": via["codes"], "gw": via["ttft_ms"],
                                              "direct": direct["ttft_ms"]}), flush=True)
            out["steps"].append(row)
        time.sleep(3)
        out["reconcile"] = s.reconcile()
        print(out["reconcile"])
    return out


if __name__ == "__main__":
    w = sys.argv[sys.argv.index("--workers") + 1] if "--workers" in sys.argv else "1"
    name = f"baseline_w{w}" + ("_noredis" if "--no-redis" in sys.argv else "")
    res = main()
    with open(f"bench/results/{name}.json", "w") as f:
        json.dump(res, f, indent=1)
