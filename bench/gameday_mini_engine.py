"""Game day: gateway engine + adapter MiniEngine against the REAL mini-inference-engine server.

    uv run python -m bench.gameday_mini_engine --engine-dir ../mini-inference-engine

Real sockets on both sides: the engine server (`python -m server`, sibling repo, GPU) is the
primary model; a fake provider (`python -m fakeprovider.server`) is the fallback. The gateway's
Engine/Ledger run in-process (no Redis needed). Phases:
  A. normal load            → every answer from the engine
  B. overload (engine --max-queue 2, 40 at once) → engine 429 → fallback before first byte
  C. engine SIGKILL once 2 engine streams have content → started streams end with stream_interrupted (no silent
     switch after content); new requests fall back (transport error), breaker opens
Writes bench/results/gameday_mini_engine.json.
"""

import argparse
import asyncio
import contextlib
import json
import os
import signal
import subprocess
import time
from collections import Counter
from pathlib import Path

import httpx

from gateway.engine import Call, Engine, Model
from gateway.ledger import Ledger
from gateway.providers import MiniEngine, OpenAICompatible
from gateway.providers.base import make_client
from gateway.providers.mini_engine import CAPS
from gateway.reliability import Breaker
from gateway.types import GatewayError, ModelRequest

ENGINE_PORT, FAKE_PORT = 8300, 9211
MSG = [{"role": "user", "content": "Explain what a KV cache is in two sentences."}]


def start(cmd, cwd, log):
    return subprocess.Popen(cmd, cwd=cwd, stdout=open(log, "w"), stderr=subprocess.STDOUT,
                            start_new_session=True)


def wait_http(url, t=600):
    t0 = time.time()
    while time.time() - t0 < t:
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(url, timeout=2).status_code < 500:
                return
        time.sleep(1)
    raise TimeoutError(url)


def stop(p, sig=signal.SIGTERM):
    with contextlib.suppress(ProcessLookupError):
        os.killpg(p.pid, sig)
    with contextlib.suppress(subprocess.TimeoutExpired):
        p.wait(60)


async def ask(e, tenant_ledger_tag, max_tokens=48, on_first=None):
    call = Call("t", ModelRequest([dict(m) for m in MSG], max_tokens,
                                  params={"temperature": 0.0}), 0.0, False,
                time.monotonic() + 120)
    trace, text, t0 = [], [], time.perf_counter()
    first = None
    try:
        async for d in e.run(call, trace):
            if d.text:
                if first is None:
                    first = time.perf_counter() - t0
                    if on_first and call.model == "mie":
                        on_first()
                text.append(d.text)
        outcome = "ok"
    except GatewayError as ex:
        outcome = ex.code if hasattr(ex, "code") else str(ex)
    return {"outcome": outcome, "attempts": [(t["model"], t["outcome"]) for t in trace
                                             if "model" in t],
            "answered_by": call.model, "ttft": first, "chars": len("".join(text))}


def make_engine(ledger):
    eng = Model("mie", MiniEngine(f"http://127.0.0.1:{ENGINE_PORT}/v1",
                                  "Qwen/Qwen2.5-0.5B-Instruct", make_client(allow_private=True)),
                0.9, 1, 1, local=True, caps=CAPS, breaker=Breaker(probes=3), ttft_timeout=30)
    fake = Model("fake", OpenAICompatible(f"http://127.0.0.1:{FAKE_PORT}/v1", "fake", "",
                                          make_client(allow_private=True)),
                 0.5, 2, 2, local=True)
    return Engine([eng, fake], ledger)


def summary(rows):
    return {"n": len(rows), "outcomes": Counter(r["outcome"] for r in rows),
            "answered_by": Counter(r["answered_by"] for r in rows),
            "first_attempt": Counter(r["attempts"][0][1] if r["attempts"] else "none"
                                     for r in rows)}


async def main_async(a, tmp: Path):
    (tmp / "ledger.db").unlink(missing_ok=True)
    led = Ledger(str(tmp / "ledger.db"))
    led.fund("1", "t", 10**12)
    out = {}
    fake = start(["uv", "run", "python", "-m", "fakeprovider.server", "--port", str(FAKE_PORT),
                  "--scenario", "ttft=20;n=10;itl=5"], ".", tmp / "fake.log")
    engine_cmd = ["uv", "run", "python", "-m", "server", "--port", str(ENGINE_PORT),
                  "--max-queue", "2"]
    eng = start(engine_cmd, a.engine_dir, tmp / "engine.log")
    try:
        wait_http(f"http://127.0.0.1:{FAKE_PORT}/log")
        wait_http(f"http://127.0.0.1:{ENGINE_PORT}/health")
        e = make_engine(led)
        # A: sequential, normal
        rows = [await ask(e, "") for _ in range(10)]
        out["A_normal"] = summary(rows)
        # B: 40 at once against a queue of 2
        rows = await asyncio.gather(*(ask(e, "", max_tokens=96) for _ in range(40)))
        out["B_overload"] = summary(rows)
        await asyncio.sleep(2)
        # C: 2 streams served by the engine; SIGKILL it once both have sent content
        e = make_engine(led)
        started = asyncio.Event()
        count = [0]

        def mark():
            count[0] += 1
            if count[0] >= 2:
                started.set()
        tasks = [asyncio.create_task(ask(e, "", max_tokens=400, on_first=mark))
                 for _ in range(2)]
        await asyncio.wait_for(started.wait(), 120)
        t_kill = time.time()
        stop(eng, signal.SIGKILL)
        rows = await asyncio.gather(*tasks)
        out["C_killed_inflight"] = summary(rows)
        rows = [await ask(e, "") for _ in range(15)]
        out["C_after_kill"] = summary(rows)
        out["C_after_kill"]["breaker_state"] = e.models[0].breaker.state
        out["kill_at"] = t_kill
    finally:
        stop(eng)
        stop(fake)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine-dir", default="../mini-inference-engine")
    a = ap.parse_args()
    tmp = Path("bench/results/gameday_mini_engine")
    tmp.mkdir(parents=True, exist_ok=True)
    out = asyncio.run(main_async(a, tmp))
    Path("bench/results/gameday_mini_engine.json").write_text(
        json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
