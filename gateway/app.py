"""HTTP data plane. One producer task owns every resource of a request; the handler only reads
from its bounded pipe, so however the client leaves, the task is cancelled and settles."""

import asyncio
import contextlib
import json
import logging
import math
import re
import time
import uuid
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from gateway.auth import App, StaticKeys, key_hash
from gateway.cache import ExactCache, SingleFlight
from gateway.db import Unavailable
from gateway.engine import Call, Engine
from gateway.events import Outbox
from gateway.idempotency import Conflict, Idempotency
from gateway.ledger import BudgetExceeded
from gateway.limits import Limits
from gateway.limits.local import TokenBucket
from gateway.pii import DenyList, Detector, Restorer, StreamRedactor, Vault
from gateway.scheduler import Scheduler
from gateway.stream import Pipe, cancel_and_wait
from gateway.telemetry import tenant_hash
from gateway.types import Delta, GatewayError, ModelRequest

__all__ = ["App", "create_app", "key_hash"]
log = logging.getLogger("gateway.app")
QUALITY = {"auto-cheap": 0.0, "auto": 0.6, "auto-strong": 0.85}
MAX_BODY = 2 * 1024 * 1024
DEADLINE_MS = (50, 300_000, 60_000)  # min, max, default


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unsupported parameters fail loudly


class Fn(Strict):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: str = Field("", max_length=20_000)
    parameters: dict = Field(default_factory=lambda: {"type": "object", "properties": {}})


class Tool(Strict):
    type: Literal["function"]
    function: Fn


class FnCall(Strict):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    arguments: str = Field(max_length=100_000)


class ToolCall(Strict):
    id: str = Field(max_length=128)
    type: Literal["function"] = "function"
    function: FnCall

    @model_validator(mode="after")
    def arguments_are_an_object(self):
        if not isinstance(json.loads(self.function.arguments or "{}"), dict):
            raise ValueError("arguments")  # noqa: TRY004 - pydantic needs ValueError
        return self


class Message(Strict):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = Field(None, max_length=100_000)
    tool_calls: list[ToolCall] | None = Field(None, max_length=64)
    tool_call_id: str | None = Field(None, max_length=128)

    @model_validator(mode="after")
    def shape(self):
        if (self.role == "tool") != (self.tool_call_id is not None):
            raise ValueError("tool_call_id")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("tool_calls")
        if self.content is None and not self.tool_calls:
            raise ValueError("content")
        return self


class FnName(Strict):
    name: str


class NamedChoice(Strict):
    type: Literal["function"]
    function: FnName


class JsonSchema(Strict):
    name: str = Field(max_length=64)
    schema_: dict = Field(alias="schema")
    strict: bool | None = None
    description: str | None = None


class ResponseFormat(Strict):
    type: Literal["text", "json_object", "json_schema"]
    json_schema: JsonSchema | None = None

    @model_validator(mode="after")
    def shape(self):
        if (self.type == "json_schema") != (self.json_schema is not None):
            raise ValueError("json_schema")
        return self


class StreamOptions(Strict):
    include_usage: bool = False


class ChatRequest(Strict):
    model: str = Field("auto", max_length=100)
    messages: list[Message] = Field(min_length=1, max_length=100)
    max_tokens: int = Field(512, ge=1, le=4096)
    max_completion_tokens: int | None = Field(None, ge=1, le=4096)
    stream: bool = False
    stream_options: StreamOptions | None = None
    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, gt=0, le=1)
    stop: str | list[str] | None = None
    seed: int | None = Field(None, ge=0, lt=2**31)
    tools: list[Tool] | None = Field(None, max_length=64)
    tool_choice: Literal["auto", "none", "required"] | NamedChoice | None = None
    response_format: ResponseFormat | None = None

    def model_request(self) -> ModelRequest:
        msgs = [m.model_dump(exclude_none=True) for m in self.messages]
        params = {k: v for k in ("temperature", "top_p", "stop", "seed")
                  if (v := getattr(self, k)) is not None}
        tc = self.tool_choice
        return ModelRequest(
            msgs, self.max_completion_tokens or self.max_tokens, params,
            [t.model_dump() for t in self.tools] if self.tools else None,
            tc.model_dump() if isinstance(tc, NamedChoice) else tc,
            self.response_format.model_dump(by_alias=True, exclude_none=True)
            if self.response_format else None)


def err(status: int, code: str, retry_after: float | None = None, headers=None) -> JSONResponse:
    h = dict(headers or {})
    if retry_after is not None:
        h["Retry-After"] = str(max(1, math.ceil(retry_after)))
    return JSONResponse({"error": {"code": code, "message": code, "type": "gateway_error"}},
                        status_code=status, headers=h)


class ClientGone(Exception):
    pass


async def wait_disconnect(receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


async def unless_gone(receive, coro):
    """Await coro, but stop if the client disconnects. Nothing here swallows cancellation."""
    t, w = asyncio.ensure_future(coro), asyncio.ensure_future(wait_disconnect(receive))
    try:
        await asyncio.wait({t, w}, return_when=asyncio.FIRST_COMPLETED)
        if t.done():
            return t.result()
        raise ClientGone
    finally:
        w.cancel()
        if not t.done():
            t.cancel()
        await asyncio.wait({t, w})


class SSE(Response):
    """Streaming response whose cleanup runs even if the client left before the first chunk.

    Starlette's StreamingResponse relies on the body generator's `finally`, which never runs if
    that generator was never started."""

    media_type = "text/event-stream"

    GRACE = 5.0  # after the deadline a socket that still does not drain is dropped

    def __init__(self, body, cleanup, headers, deadline: float):
        super().__init__(b"", headers=headers)
        self.deadline = deadline
        del self.headers["content-length"]
        self.body_iter, self.cleanup = body, cleanup

    async def __call__(self, scope, receive, send):
        async def pump():
            await send({"type": "http.response.start", "status": 200,
                        "headers": self.raw_headers})
            async for chunk in self.body_iter:
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        try:
            with contextlib.suppress(ClientGone, OSError):  # TimeoutError is an OSError
                async with asyncio.timeout(max(0.0, self.deadline - time.monotonic())
                                           + self.GRACE):
                    await unless_gone(receive, pump())
        finally:
            await self.cleanup()


async def read_body(request: Request, limit: int = MAX_BODY) -> bytes:
    n = request.headers.get("content-length", "0")
    if not n.isdigit() or int(n) > limit:
        raise GatewayError(413, "body_too_large")
    buf = bytearray()
    async for part in request.stream():
        buf += part
        if len(buf) > limit:
            raise GatewayError(413, "body_too_large")
    return bytes(buf)


class Services:
    """Everything a request may use. Optional parts are None when switched off."""

    def __init__(self, engine: Engine, keys, limits: Limits, detector: Detector | None = None,
                 scheduler: Scheduler | None = None, outbox: Outbox | None = None,
                 idem: Idempotency | None = None, cache: ExactCache | None = None,
                 metrics_token: str = "", max_requests: int = 2000):
        self.engine, self.keys, self.limits, self.tel = engine, keys, limits, engine.tel
        self.detector = detector or Detector()
        self.scheduler = scheduler or Scheduler(lambda: 256)
        self.outbox, self.idem, self.cache = outbox, idem, cache
        self.metrics_token, self.flights = metrics_token, SingleFlight()
        self.tasks: set[asyncio.Task] = set()
        self.policies = None  # gateway.policy.Store
        self.gate = None  # callable(policy body) -> gate result
        self.events_path = None
        self.max_requests, self.active = max_requests, 0

    def spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    def refresh_gauges(self) -> None:
        for k, v in (("inflight", self.scheduler.inflight), ("queued", self.scheduler.queued()),
                     ("limit", self.scheduler.limit()), ("shed", self.scheduler.shed),
                     ("redis_degraded", self.limits.degraded_count),
                     ("db_queue", self.engine.ledger.db.depth()),
                     ("tasks", len(asyncio.all_tasks()))):
            self.tel.gauge.labels(k).set(v)

    async def drain(self) -> None:
        while self.tasks:
            await asyncio.wait(set(self.tasks))


class Flight:
    """One request. `produce` runs in its own task and is the only owner of holds and slots."""

    def __init__(self, sv: Services, app: App, req: ChatRequest, raw: bytes, deadline: float,
                 local_only: bool, idem_key: str, subject: str, no_store: bool, span):
        self.sv, self.app, self.req, self.raw, self.deadline = sv, app, req, raw, deadline
        self.local_only, self.idem_key, self.subject = local_only, idem_key, subject
        self.no_store, self.span = no_store, span
        self.rid = f"chatcmpl-{uuid.uuid4().hex}"
        self.pipe, self.trace = Pipe(), []
        self.model, self.cached, self.finish = "", "off", None
        self.usage: dict | None = None
        self.started = time.time()
        self.t0 = time.monotonic()
        self.text: list[str] = []
        self.calls: dict[int, dict] = {}
        self.outcome, self.status = "cancelled", 499
        self.explain: dict = {}
        self.task_class = ""
        self.task = sv.spawn(self.produce())

    async def close(self) -> None:
        if not self.task.done():
            await cancel_and_wait(self.task)

    # --- producer ---
    async def put(self, d: Delta) -> None:
        size = len(d.text) * 4 + (len(json.dumps(d.tool_calls)) if d.tool_calls else 0) + 64
        await self.pipe.put(d, size, self.deadline)

    async def produce(self) -> None:
        sv, claim, error = self.sv, None, None
        try:
            if self.idem_key:
                if sv.idem is None:
                    raise GatewayError(400, "idempotency_not_supported")
                claim = await self._claim()
                if claim.replay is not None:
                    await self._replay(claim.replay)
                    self.cached, claim = "idempotent", None
                    self.outcome, self.status = "replayed", 200
                    return
            await self._limited()
            self.outcome, self.status = "ok", 200
        except GatewayError as e:
            error = e
        except BudgetExceeded:
            error = GatewayError(402, "budget_exceeded")
        except Conflict as e:
            error = GatewayError(409, e.code)
        except Unavailable:
            error = GatewayError(503, "ledger_unavailable", 1)
        except TimeoutError:
            error = GatewayError(504, "deadline")  # slow client held the pipe past the deadline
        except asyncio.CancelledError:
            error = GatewayError(499, "client_cancelled")
            raise
        except Exception as e:  # noqa: BLE001 - never leak exception text to the client
            log.error("internal error: %s", type(e).__name__)
            error = GatewayError(500, "internal")
        finally:
            if error is not None:
                self.outcome, self.status = error.code, error.status
            self._finish(claim, error)
            self.pipe.close(error)

    async def _claim(self):
        """A cancelled waiter must not leave a key claimed by nobody."""
        t = self.sv.spawn(self.sv.idem.begin(
            self.app.tenant, self.app.id, self.idem_key, self.raw,
            max(1.0, self.deadline - time.monotonic()) + 60))
        try:
            return await asyncio.shield(t)
        except asyncio.CancelledError:
            def undo(x):
                if not x.cancelled() and x.exception() is None and x.result().replay is None:
                    self.sv.idem.release(x.result())
            t.add_done_callback(undo)
            raise

    def result(self) -> dict:
        calls = [self.calls[i] for i in sorted(self.calls)]
        return {"text": "".join(self.text), "calls": calls, "finish": self.finish,
                "usage": self.usage, "model": self.model}

    def _finish(self, claim, error: GatewayError | None) -> None:
        """Synchronous on purpose: runs to the end even when the task is being cancelled."""
        sv = self.sv
        if claim is not None:
            billed = any("attempt_id" in t for t in self.trace)
            if error is None:
                sv.idem.finish(claim, self.result())
            elif billed:
                status = 409 if error.status == 499 else error.status
                sv.idem.finish(claim, {"error": error.code, "status": status})
            else:
                sv.idem.release(claim)
        cost = sum(t.get("cost_micros", 0) for t in self.trace)
        if sv.outbox:
            sv.outbox.submit("request", {
                "request_id": self.rid, "tenant": self.app.tenant, "app": self.app.id,
                "key_id": self.app.key_id, "outcome": self.outcome, "status": self.status,
                "model": self.model, "cache": self.cached, "cost_micros": cost,
                "started_at": self.started, "seconds": time.monotonic() - self.t0,
                "route": [{"model": t["model"], "outcome": t["outcome"],
                           "cost_micros": t.get("cost_micros", 0)} for t in self.trace],
                "explain": self.explain})
        sv.tel.requests.labels(str(self.status), self.model or "none").inc()
        sv.tel.latency.labels(self.model or "none").observe(time.monotonic() - self.t0)
        sv.tel.end(self.span, None if self.status < 400 else self.outcome,
                   gateway__request_id=self.rid, gateway__status=self.status,
                   gateway__outcome=self.outcome, gateway__cost_micros=cost,
                   gateway__cache=self.cached, gen_ai__response__model=self.model or None)

    async def _replay(self, r: dict) -> None:
        if "error" in r:
            raise GatewayError(r["status"], r["error"])
        self.model, self.usage, self.finish = r["model"], r["usage"], r["finish"]
        self.text, self.calls = [r["text"]], {c["index"]: c for c in r["calls"]}
        if r["text"]:
            await self.put(Delta(r["text"]))
        if r["calls"]:
            await self.put(Delta(tool_calls=r["calls"]))

    async def _limited(self) -> None:
        sv, app = self.sv, self.app
        key = f"{app.tenant}/{app.id}"
        with self._stage("limits"):
            if not await sv.limits.take(key, app.rate, app.burst):
                raise GatewayError(429, "rate_limited", 1)
            mreq = self.req.model_request()
            name = self.req.model
            if name not in QUALITY and name not in app.models:
                raise GatewayError(400, "model_not_allowed")
            call = Call(app.tenant, mreq, QUALITY.get(name, 0.0), self.local_only,
                        self.deadline, None if name in QUALITY else name, app.id, self.rid,
                        span=self.span, task_class=self.task_class)
            pool = sv.engine.pool(call)
            self.explain = call.explain
            if not pool:
                raise GatewayError(400, "no_eligible_model")
            est = max(sv.engine.estimate(mreq, m) for m in pool) + mreq.max_tokens
            if not await sv.limits.reserve_tokens(key, self.rid, est, app.tpm):
                raise GatewayError(429, "token_quota_exceeded", 5)
        try:
            await self._private(call, est)
        finally:
            # nothing billed (rejected, cache hit): give the whole reservation back
            rows = [t for t in self.trace if t.get("attempt_id")]
            used = sum(t["input_tokens"] + t["output_tokens"] for t in rows)
            sv.spawn(sv.limits.settle_tokens(key, self.rid, used))

    def _mask(self, vault: Vault, r: ModelRequest) -> None:
        for m in r.messages:
            if m.get("content"):
                m["content"] = vault.mask(m["content"])
            for t in m.get("tool_calls") or ():
                args = vault.mask_tree(json.loads(t["function"]["arguments"] or "{}"))
                t["function"]["arguments"] = json.dumps(args, ensure_ascii=False)
        if r.tools:
            r.tools = vault.mask_tree(r.tools)
        if r.response_format:
            r.response_format = vault.mask_tree(r.response_format)

    async def _private(self, call: Call, est: int) -> None:
        vault = Vault(self.sv.detector)
        try:
            with self._stage("pii") as s:
                try:
                    if sum(map(len, call.req.texts())) > 8000:
                        await asyncio.to_thread(self._mask, vault, call.req)
                    else:
                        self._mask(vault, call.req)
                except Exception as e:  # noqa: BLE001 - detector broken: never send it outside
                    log.error("pii detector failed: %s", type(e).__name__)
                    self.sv.tel.events.labels("pii_failed").inc()
                    if not self.local_only:
                        raise GatewayError(503, "pii_unavailable", 5) from None
                s.set_attribute("gateway.pii_count", len(vault.fwd))
            await self._cached(call, vault, est)
        finally:
            vault.clear()

    async def _cached(self, call: Call, vault: Vault, est: int) -> None:
        c, r = self.sv.cache, call.req
        usable = (c is not None and self.app.cache and not self.no_store and not vault.fwd
                  and not self.local_only and r.params.get("temperature") == 0
                  and not r.tools and not any(m["role"] == "tool" for m in r.messages))
        if not usable:
            return await self._admitted(call, vault, est)
        key = c.key(self.app.tenant, self.app.id, self.subject, {
            "model": self.req.model, "messages": r.messages, "max_tokens": r.max_tokens,
            "params": r.params, "format": r.response_format})
        while True:
            with self._stage("cache"):
                hit, epoch = await c.get(self.app.tenant, self.subject, key)
            if hit is None:
                lead = self.sv.flights.lead(key)
                if not callable(lead):
                    async with asyncio.timeout_at(asyncio.get_running_loop().time() + max(
                            0.0, self.deadline - time.monotonic())):
                        hit = await lead
                    if hit is None:
                        continue  # the leader failed: compete to lead
            if hit is not None:
                self.cached = "hit"
                return await self._replay(hit)
            break
        value = None
        try:
            self.cached = "miss"
            await self._admitted(call, vault, est)
            if self.finish == "stop":
                value = self.result()
                await c.put(self.app.tenant, self.subject, key, epoch, value)
        finally:
            lead(value)
        return None

    async def _admitted(self, call: Call, vault: Vault, est: int) -> None:
        sch = self.sv.scheduler
        with self._stage("queue") as s:
            waited = await sch.acquire(self.app.tenant, est, self.app.weight, self.app.priority,
                                       self.deadline)
            s.set_attribute("gateway.queue_wait_ms", waited * 1000)
        t = time.monotonic()
        try:
            await self._call(call, vault)
        finally:
            sch.release(time.monotonic() - t)

    async def _call(self, call: Call, vault: Vault) -> None:
        restore = self.app.pii_restore
        red, res = StreamRedactor(), Restorer(vault, restore)
        deny = DenyList(self.app.deny_output)
        args: dict[int, Restorer] = {}
        gen = self.sv.engine.run(call, self.trace)

        async def text(s: str) -> None:
            if s:
                self.text.append(s)
                await self.put(Delta(s))
        try:
            async for d in gen:
                self.model = call.model
                if d.text:
                    await text(deny.feed(res.feed(red.feed(d.text))))
                for t in d.tool_calls or ():
                    await self._tool(t, args.setdefault(t["index"],
                                                        Restorer(vault, restore, True)))
                if d.finish:
                    self.finish = d.finish
        finally:
            await gen.aclose()
        await text(deny.feed(res.feed(red.feed("", True), True), True))
        for i, r in args.items():
            tail = r.feed("", True)
            if tail:
                await self._tool({"index": i, "function": {"arguments": tail}}, None)
        last = self.trace[-1]
        self.usage = {"prompt_tokens": last["input_tokens"],
                      "completion_tokens": last["output_tokens"],
                      "total_tokens": last["input_tokens"] + last["output_tokens"]}

    async def _tool(self, t: dict, r: Restorer | None) -> None:
        fn = dict(t["function"])
        if r is not None and "arguments" in fn:
            fn["arguments"] = r.feed(fn["arguments"])
        t = {**t, "function": fn}
        have = self.calls.setdefault(t["index"], {
            "index": t["index"], "id": t.get("id", ""), "type": "function",
            "function": {"name": "", "arguments": ""}})
        have["function"]["name"] += fn.get("name", "")
        have["function"]["arguments"] += fn.get("arguments", "")
        await self.put(Delta(tool_calls=[t]))

    @contextlib.contextmanager
    def _stage(self, name: str):
        s = self.sv.tel.span(name, self.span)
        error = None
        try:
            yield s
        except BaseException as e:
            error = e.code if isinstance(e, GatewayError) else type(e).__name__
            raise
        finally:
            self.sv.tel.end(s, error)


def create_app(engine, keys=None, limiter=None, services: Services | None = None,
               lifespan=None, admin=None) -> FastAPI:
    """keys: KeyStore, StaticKeys or {sha256(key): App}. limiter may be a TokenBucket whose
    rate and burst become the limit for every app (tests)."""
    sv = services
    if sv is None:
        if isinstance(keys, dict):
            keys = StaticKeys(keys)
        if isinstance(limiter, TokenBucket) and isinstance(keys, StaticKeys):
            for a in keys.keys.values():
                a.rate, a.burst = limiter.rate, limiter.burst
        sv = Services(engine, keys, limiter if isinstance(limiter, Limits) else Limits())
    api = FastAPI(title="LLM Gateway", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    api.state.sv = sv

    @api.exception_handler(RequestValidationError)
    async def invalid(_, __):
        return err(400, "invalid_request")  # never echo the input back

    @api.exception_handler(Exception)
    async def crash(_, e):
        log.error("unhandled: %s", type(e).__name__)
        return err(500, "internal")

    @api.get("/health")
    async def health():
        return {"status": "ok"}

    @api.get("/ready")
    async def ready():
        try:
            async with asyncio.timeout(2):
                await sv.engine.ledger.db.run(lambda db: db.execute("SELECT 1").fetchone())
        except Exception:  # noqa: BLE001
            return err(503, "ledger_unavailable")
        return {"status": "ok"}

    @api.get("/metrics")
    async def metrics(request: Request):
        import hmac
        want = f"Bearer {sv.metrics_token}"
        if not sv.metrics_token or not hmac.compare_digest(
                request.headers.get("authorization", "").encode(), want.encode()):
            return err(404, "not_found")
        sv.refresh_gauges()
        return PlainTextResponse(sv.tel.render())

    async def identify(request: Request) -> App:
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        try:
            app = await sv.keys.lookup(key) if scheme.lower() == "bearer" else None
        except Unavailable:
            raise GatewayError(503, "auth_unavailable", 1) from None
        if app is None:
            raise GatewayError(401, "invalid_key")
        return app
    api.state.identify = identify

    @api.get("/v1/models")
    async def models(request: Request):
        try:
            app = await identify(request)
        except GatewayError as e:
            return err(e.status, e.code, e.retry_after)
        names = {m.name for m in sv.engine.models}
        ids = [*QUALITY, *(m for m in app.models if m in names)] if app.can("call") else []
        return {"object": "list", "data": [{"id": i, "object": "model", "created": 0,
                                            "owned_by": "gateway"} for i in ids]}

    @api.post("/v1/chat/completions")
    async def chat(request: Request):
        if sv.active >= sv.max_requests:
            return err(503, "too_many_requests_in_flight", 1)
        sv.active += 1
        flight = None
        handed = False

        async def cleanup():
            sv.active -= 1
            if flight is not None:
                await flight.close()
        try:
            flight = await start(request)
            h = {"X-Request-Id": flight.rid, "Cache-Control": "no-store"}
            try:
                first = await unless_gone(request.receive, flight.pipe.get())
            except StopAsyncIteration:
                first = None
            except GatewayError as e:
                return err(e.status, e.code, e.retry_after, h)
            if flight.req.stream:
                handed = True
                return SSE(events(flight, first), cleanup,
                           {**h, "X-Cache": flight.cached}, flight.deadline)
            try:
                await unless_gone(request.receive, collect(flight))
            except GatewayError as e:
                return err(e.status, e.code, e.retry_after, h)
            return JSONResponse(completion(flight), headers={**h, "X-Cache": flight.cached})
        except ClientGone:
            return Response(status_code=499)
        except GatewayError as e:
            return err(e.status, e.code, e.retry_after)
        finally:
            if not handed:
                await cleanup()

    async def start(request: Request) -> Flight:
        hd = request.headers
        span = sv.tel.span("gateway.chat", remote=hd.get("traceparent"),
                           gen_ai__operation__name="chat")
        try:
            app = await identify(request)
            if not app.can("call"):
                raise GatewayError(403, "role_cannot_call")
            raw_ms = hd.get("x-request-deadline-ms", str(DEADLINE_MS[2]))
            if not re.fullmatch(r"\d{1,9}", raw_ms):
                raise GatewayError(400, "invalid_deadline")
            ms = min(max(int(raw_ms), DEADLINE_MS[0]), DEADLINE_MS[1])
            data_class = hd.get("x-data-class", "")
            if data_class not in ("", "public", "internal", "personal"):
                raise GatewayError(400, "invalid_data_class")
            idem, subject = hd.get("idempotency-key", ""), hd.get("x-subject-id", "")
            if len(idem) > 255 or len(subject) > 255:
                raise GatewayError(400, "invalid_header")
            deadline = time.monotonic() + ms / 1000
            try:
                async with asyncio.timeout(ms / 1000):
                    raw = await read_body(request)
            except TimeoutError:
                raise GatewayError(408, "slow_request_body") from None
            try:
                req = ChatRequest.model_validate_json(raw)
            except (ValidationError, ValueError, RecursionError):
                raise GatewayError(400, "invalid_request") from None
            span.set_attribute("gateway.tenant_hash", tenant_hash(app.tenant))
            # the header can only tighten
            local_only = app.local_only or data_class == "personal"
            task_class = hd.get("x-task-class", "")
            pol = sv.engine.policy.body if sv.engine.policy else {}
            if task_class and task_class not in (pol.get("classes") or {}) \
                    and task_class not in (pol.get("constraints") or {}):
                raise GatewayError(400, "unknown_task_class")
            f = Flight(sv, app, req, raw, deadline, local_only, idem, subject,
                       "no-store" in hd.get("cache-control", ""), span)
            f.task_class = task_class
            return f
        except BaseException as e:
            sv.tel.end(span, e.code if isinstance(e, GatewayError) else type(e).__name__)
            if isinstance(e, GatewayError):
                sv.tel.requests.labels(str(e.status), "none").inc()
            raise

    async def collect(f: Flight) -> None:
        with contextlib.suppress(StopAsyncIteration):
            while True:
                await f.pipe.get()

    def completion(f: Flight) -> dict:
        r = f.result()
        msg: dict = {"role": "assistant", "content": r["text"] or None}
        if r["calls"]:
            msg["tool_calls"] = [{k: v for k, v in c.items() if k != "index"}
                                 for c in r["calls"]]
        else:
            msg["content"] = r["text"]
        return {"id": f.rid, "object": "chat.completion", "created": int(f.started),
                "model": f.model, "usage": f.usage,
                "choices": [{"index": 0, "finish_reason": f.finish, "message": msg}]}

    async def events(f: Flight, first: Delta | None):
        opts = f.req.stream_options
        usage_on = bool(opts and opts.include_usage)

        def event(choices, **extra):
            d = {"id": f.rid, "object": "chat.completion.chunk", "created": int(f.started),
                 "model": f.model, "choices": choices, **extra}
            if usage_on and "usage" not in d:
                d["usage"] = None
            return f"data: {json.dumps(d, ensure_ascii=False)}\n\n".encode()

        def chunk(delta, finish=None):
            return event([{"index": 0, "delta": delta, "finish_reason": finish}])
        try:
            yield chunk({"role": "assistant", "content": ""})
            d = first
            while d is not None:
                delta: dict = {}
                if d.text:
                    delta["content"] = d.text
                if d.tool_calls:
                    delta["tool_calls"] = d.tool_calls
                yield chunk(delta)
                try:
                    d = await f.pipe.get()
                except StopAsyncIteration:
                    d = None
            yield chunk({}, f.finish)
            if usage_on:
                yield event([], usage=f.usage)
            yield b"data: [DONE]\n\n"
        except GatewayError as e:
            # After content: report inside the stream, no [DONE], no other model.
            yield f"data: {json.dumps({'error': {'code': e.code}})}\n\n".encode()

    if admin is not None:
        admin(api, sv, identify)
    return api


