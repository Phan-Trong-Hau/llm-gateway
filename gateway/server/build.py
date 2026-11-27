"""Assemble the gateway from operator config. Secrets come from the environment by name only."""

import asyncio
import contextlib
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from gateway import admin, tokens
from gateway.app import Services, create_app
from gateway.auth import KeyStore
from gateway.cache import ExactCache
from gateway.crypto import Box
from gateway.db import Database
from gateway.engine import ALL_CAPS, Engine, Model
from gateway.events import Outbox, SqliteSink, Worker
from gateway.idempotency import Idempotency
from gateway.ledger import Ledger
from gateway.limits import Limits, RedisGate
from gateway.overload import AdaptiveLimit
from gateway.pii import Detector
from gateway.pricing import PriceBook
from gateway.providers import Anthropic, MiniEngine, Ollama, OpenAICompatible
from gateway.providers.base import check_url, make_client
from gateway.providers.mini_engine import CAPS as MINI_CAPS
from gateway.reliability import Breaker, Bulkhead, RetryBudget
from gateway.scheduler import Scheduler
from gateway.telemetry import TailSampler, Telemetry

log = logging.getLogger("gateway.server")


@dataclass
class Settings:
    config: Path
    db: Path
    master_key: bytes
    redis_url: str = ""
    otlp: str = ""
    metrics_token: str = ""

    @classmethod
    def from_env(cls, env=os.environ):
        key = bytes.fromhex(env.get("GATEWAY_MASTER_KEY", ""))
        if len(key) < 32:
            raise SystemExit("GATEWAY_MASTER_KEY must be 64 hex characters")
        return cls(Path(env.get("GATEWAY_CONFIG", "config/gateway.json")),
                   Path(env.get("GATEWAY_DB", "data/gateway.db")), key,
                   env.get("REDIS_URL", ""), env.get("OTLP_ENDPOINT", ""),
                   env.get("METRICS_TOKEN", ""))


def build_model(c: dict) -> Model:
    local = bool(c.get("local", False))
    url = check_url(c["base_url"], allow_private=local)
    client = make_client(allow_private=local)
    secret = os.environ.get(c["api_key_env"], "") if c.get("api_key_env") else ""
    if c.get("api_key_env") and not secret:
        raise SystemExit(f"{c['api_key_env']} is not set")
    kind = c["kind"]
    caps = ALL_CAPS
    if kind == "openai":
        p = OpenAICompatible(url, c["model"], secret, client)
    elif kind == "ollama":
        p, caps = Ollama(url, c["model"], client), ALL_CAPS - {"tool_choice"}
    elif kind == "mini_engine":
        p, caps = MiniEngine(url, c["model"], client), MINI_CAPS
    elif kind == "anthropic":
        p = Anthropic(url, c["model"], secret, client)
        caps = ALL_CAPS - {"seed", "json_object", "json_schema"}
    else:
        raise SystemExit("unknown provider kind")
    if "caps" in c:
        caps = frozenset(c["caps"]) & caps
    return Model(c["name"], p, float(c["quality"]), None, None, local, caps=caps,
                 context=c.get("context", 1_000_000), vendor=kind,
                 breaker=Breaker(probes=3), bulkhead=Bulkhead(c.get("bulkhead", 256)),
                 ttft_timeout=c.get("ttft_timeout", 30.0), idle_timeout=c.get("idle_timeout", 30),
                 estimate=tokens.load(Path(__file__).parents[1] / "token_margin.json",
                                      c.get("tokenizer", "")))


async def forever(interval: float, fn, name: str):
    while True:
        await asyncio.sleep(interval)
        try:
            await fn()
        except Exception as e:  # noqa: BLE001
            log.warning("%s failed: %s", name, type(e).__name__)


def build(s: Settings, models: list[Model] | None = None, with_worker: bool = True):
    cfg = json.loads(s.config.read_text()) if s.config.exists() else {}
    s.db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = Database(str(s.db))
    with contextlib.suppress(OSError):
        os.chmod(s.db, 0o600)
    ledger, box, book = Ledger(str(s.db), db), Box(s.master_key), PriceBook(db)
    proc = TailSampler(BatchSpanProcessor(OTLPSpanExporter(s.otlp, timeout=2))) if s.otlp else None
    tel = Telemetry(proc)
    gate = RedisGate(s.redis_url) if s.redis_url else None
    adaptive = AdaptiveLimit(**cfg.get("adaptive", {}))
    models = models if models is not None else [build_model(c) for c in cfg.get("models", [])]
    engine = Engine(models, ledger, cfg.get("max_attempts", 2), book,
                    RetryBudget(**cfg.get("retry_budget", {})), tel, adaptive)
    sv = Services(
        engine, KeyStore(db), Limits(gate, cfg.get("degraded_share", 0.25)),
        Detector.default(), Scheduler(adaptive, **cfg.get("scheduler", {})), Outbox(db),
        Idempotency(db, box), ExactCache(gate, box, cfg.get("policy_version", "1")) if gate
        else None, s.metrics_token)
    from gateway.policy import Store
    from gateway.policy.runtime import Active
    store = Store(db, box.mac("policy-key", b"v1").encode(), {
        m.name: {"local": m.local, "priced": book.at(m.name, time.time()) is not None}
        for m in models})
    engine.policy = Active(store, cfg.get("policy") or {"default": models[0].name} if models
                           else {})
    sv.policies, sv.events_path = store, str(s.db.with_suffix(".events.db"))
    if cfg.get("gate_baseline") is not None:
        from eval.gate import make_gate
        sv.gate = make_gate(lambda: (store.active() or (0, cfg["gate_baseline"]))[1])
    worker = Worker(db, SqliteSink(str(s.db.with_suffix(".events.db")))) if with_worker else None

    @contextlib.asynccontextmanager
    async def lifespan(_):
        book.refresh()

        async def sweep():
            await asyncio.wrap_future(ledger.submit_sweep())

        async def purge():
            await asyncio.wrap_future(sv.idem.purge())

        async def prices():
            await asyncio.to_thread(book.refresh)
        async def gauges():
            sv.refresh_gauges()
        async def policy():
            await asyncio.to_thread(engine.policy.refresh)
        await policy()
        bg = [asyncio.create_task(forever(2, gauges, "gauges")),
              asyncio.create_task(forever(5, policy, "policy refresh")),
              asyncio.create_task(forever(10, sweep, "sweep")),
              asyncio.create_task(forever(300, purge, "idempotency purge")),
              asyncio.create_task(forever(5, prices, "price refresh"))]
        if worker:
            bg.append(asyncio.create_task(worker.run()))
        yield
        for t in list(sv.tasks):
            t.cancel()
        await sv.drain()
        for t in bg:
            t.cancel()
        await asyncio.gather(*bg, return_exceptions=True)
        db.close()  # commits everything still queued
        if worker:
            worker.sink.close()
        if gate:
            await gate.close()
        tel.shutdown()
    api = create_app(engine, services=sv, lifespan=lifespan, admin=admin.install)
    return api
