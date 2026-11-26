"""Send one failing-over request through the real server to Jaeger and print the span names."""

import json
import os
import time
import urllib.request

os.environ["BENCH_OTLP"] = "http://127.0.0.1:9218/v1/traces"
from bench.load import go
from bench.stack import stack

with stack(fports=(9210, 9211), scenarios={0: "status=503", 1: "n=3"}) as s:
    go(9200, {"t": (s.keys["t"], 1)}, 5, 2, 1, warm=0)
time.sleep(3)
d = json.load(urllib.request.urlopen(
    "http://127.0.0.1:9268/api/traces?service=llm-gateway&limit=20"))["data"]
print(len(d), "traces kept;", sorted({x["operationName"] for t in d[:1] for x in t["spans"]}))
