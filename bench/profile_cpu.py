"""Run the gateway as a child of py-spy (ptrace allows that without sudo), load it, and write a
flame graph plus a table of leaf functions. Usage: python -m bench.profile_cpu [rate]"""

import sys
from collections import Counter

import bench.stack as bs
from bench.load import go


def main(rate, fmt, out):
    real = bs.subprocess.Popen

    def popen(cmd, **k):
        if "gateway.server.main" in cmd:
            cmd = [sys.executable.replace("python3", "py-spy").replace("python", "py-spy"),
                   "record", "-o", out, "-f", fmt, "-r", "200", "-d", "18", "--", *cmd]
        return real(cmd, **k)
    bs.subprocess.Popen = popen
    try:
        with bs.stack(scenarios={0: "ttft=50;n=10;itl=5"}) as s:
            r = go(9200, {"t": (s.keys["t"], 1)}, rate, 12, 1)
            print(r["t"])
            s.gw.wait(40)
    finally:
        bs.subprocess.Popen = real


if __name__ == "__main__":
    rate = float(sys.argv[1]) if len(sys.argv) > 1 else 100
    main(rate, "flamegraph", "bench/results/flame.svg")
    main(rate, "raw", "bench/results/stacks.txt")
    leaf, incl, total = Counter(), Counter(), 0
    for line in open("bench/results/stacks.txt"):
        st, _, n = line.rpartition(" ")
        fr, n = st.split(";"), int(n)
        total += n
        leaf[fr[-1]] += n
        for f in set(fr):
            incl[f] += n
    print("leaf")
    for f, n in leaf.most_common(25):
        print(f"{n/total:6.1%} {f}")
    print("inclusive")
    for f, n in incl.most_common(45):
        print(f"{n/total:6.1%} {f}")
