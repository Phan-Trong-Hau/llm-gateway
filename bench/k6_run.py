"""k6 in a container (host network, memory cap) against the gateway: total latency, no stream."""

import json
import subprocess

from bench.stack import ROOT, stack

with stack(scenarios={0: "ttft=50;n=10;itl=5"}, workers=3) as s:
    p = subprocess.run(
        ["sudo", "-n", "docker", "run", "--rm", "-i", "--name", "llm-gateway-k6", "--network",
         "host", "--memory", "512m", "--cpus", "2", "-e",
         "URL=http://127.0.0.1:9200/v1/chat/completions", "-e", f"KEY={s.keys['t']}",
         "grafana/k6:1.4.0", "run", "--quiet", "--summary-export=/dev/stderr", "-"],
        stdin=open(ROOT / "bench/k6.js"), capture_output=True, text=True, check=False)
m = json.loads(p.stderr[p.stderr.index("{"):p.stderr.rindex("}") + 1])["metrics"]
out = {k: v for k, v in m.items() if "scenario:" in k}
(ROOT / "bench/results/k6.json").write_text(json.dumps(out, indent=1))
for k, v in sorted(out.items()):
    print(k, v)
