"""Route -> reserve -> call with fallback -> settle. Never switches model mid-answer."""

import asyncio
import random
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field

from gateway import tokens
from gateway.ledger import Ledger
from gateway.overload import AdaptiveLimit
from gateway.pricing import Price, PriceBook
from gateway.providers import Provider
from gateway.reliability import Breaker, Bulkhead, RetryBudget, backoff, sleep_within
from gateway.telemetry import Telemetry
from gateway.types import Delta, GatewayError, ModelRequest, ProviderError, Usage

ALL_CAPS = frozenset({"tools", "tool_choice", "json_object", "json_schema", "temperature",
                      "top_p", "stop", "seed"})
# Answers that prove the provider did no work; anything else may have been billed.
NOT_BILLED = {"rate_limited", "auth", "rejected", "unsupported", "blocked_address",
              "redirect_blocked"}
HOLD_GRACE = 60.0  # a hold outlives its deadline, so the sweeper cannot race a live request
NO_RETRY_SAME = {"auth", "blocked_address", "redirect_blocked", "unsupported"}


@dataclass
class Model:
    name: str
    provider: Provider
    quality: float
    in_price: int | None  # micro-dollars per million tokens; None = not priced
    out_price: int | None
    local: bool = False
    breaker: Breaker = field(default_factory=Breaker)
    cached_price: int | None = None
    caps: frozenset = ALL_CAPS
    context: int = 1_000_000
    bulkhead: Bulkhead = field(default_factory=Bulkhead)
    ttft_timeout: float = 30.0
    idle_timeout: float = 30.0
    estimate: object = tokens.upper_bound
    vendor: str = "unknown"

    def price(self, book: PriceBook | None, when: float) -> Price | None:
        if book is not None:
            return book.at(self.name, when)
        if self.in_price is None or self.out_price is None:
            return None
        c = self.in_price if self.cached_price is None else self.cached_price
        return Price(self.in_price, self.out_price, c)


@dataclass
class Call:
    tenant: str
    req: ModelRequest
    min_quality: float = 0.0
    local_only: bool = False
    deadline: float = 0.0  # monotonic
    only: str | None = None  # explicit model name
    app: str = ""
    request_id: str = ""
    model: str = ""  # model answering now
    span: object = None
    task_class: str = ""
    explain: dict = field(default_factory=dict)


def candidates(models: list[Model], min_quality: float, local_only: bool,
               needs: set[str] = frozenset(), book: PriceBook | None = None,
               only: str | None = None, when: float | None = None) -> list[Model]:
    """Hard constraints first, then cheapest. Unpriced models are never used under a budget."""
    when = time.time() if when is None else when
    ok = []
    for m in models:
        p = m.price(book, when)
        if p is None or (m.name != only if only else m.quality < min_quality) \
                or (local_only and not m.local) or not needs <= m.caps:
            continue
        ok.append((p.input + p.output, m.name, m))
    return [m for *_, m in sorted(ok, key=lambda x: x[:2])]


class Engine:
    def __init__(self, models: list[Model], ledger: Ledger, max_attempts: int = 2,
                 book: PriceBook | None = None, retry_budget: RetryBudget | None = None,
                 telemetry: Telemetry | None = None, adaptive: AdaptiveLimit | None = None,
                 rng: random.Random | None = None, policy=None):
        self.models, self.ledger, self.max_attempts, self.book = models, ledger, max_attempts, book
        self.retries = retry_budget or RetryBudget()
        # Another model is not the same retry storm, but it is still capped: at most one extra
        # call per request on average.
        self.fallbacks = RetryBudget(ratio=1.0, burst=100)
        self.tel = telemetry or Telemetry()
        self.adaptive, self.inflight = adaptive, 0
        self.rng = rng or random.Random()
        self.settling: set = set()
        self.policy = policy  # gateway.policy.runtime.Active or None

    def estimate(self, req: ModelRequest, m: Model | None = None) -> int:
        est = m.estimate if m else tokens.upper_bound
        return tokens.count_input(req.texts(), len(req.messages), est)

    def pool(self, call: Call) -> list[Model]:
        """Hard filter with a reason for every model left out, then the router orders what is
        left. Filled into call.explain; nothing a router does can add a model back."""
        from gateway.router import order, prompt_text
        body = self.policy.body if self.policy else {}
        cls = (body.get("classes") or {}).get(call.task_class, {})
        local_only = call.local_only or ("personal" in (body.get("constraints") or {})
                                         and call.task_class == "personal")
        min_q = cls.get("min_quality", call.min_quality) if not call.only else 0
        allow, needs, when = cls.get("allow"), call.req.needs(), time.time()
        ok, rejected = [], []
        for m in self.models:
            p = m.price(self.book, when)
            why = ("unpriced" if p is None else
                   "not_requested" if call.only and m.name != call.only else
                   "not_allowed_by_policy" if allow is not None and m.name not in allow else
                   "below_quality" if m.quality < min_q else
                   "local_only" if local_only and not m.local else
                   "missing_capability" if not needs <= m.caps else
                   "context_too_small" if self.estimate(call.req, m) + call.req.max_tokens
                   > m.context else None)
            if why:
                rejected.append({"model": m.name, "reason": why})
            else:
                ok.append((p.input + p.output, m.name, m, p))
        ok.sort(key=lambda x: x[:2])
        pool = [x[2] for x in ok]
        default = body.get("default")
        if not pool and default and any(r["model"] == default and r["reason"] == "below_quality"
                                         for r in rejected):
            # SPEC step 4: nobody meets the class threshold, the default still passes hard rules
            m = next(x for x in self.models if x.name == default)
            pool = [m]
            rejected = [r for r in rejected if r["model"] != default]
            call.explain["used_default"] = True
        call.explain.update({
            "policy_version": self.policy.version if self.policy else 0,
            "class": call.task_class, "rejected": rejected,
            "candidates": [{"model": n, "price_in": p.input, "price_out": p.output}
                           for _, n, _, p in ok]})
        return order(body.get("router") or {}, pool, prompt_text(call.req.messages),
                     call.explain)

    async def run(self, call: Call, trace: list[dict]) -> AsyncIterator[Delta]:
        pool = self.pool(call)
        if not pool:
            raise GatewayError(400, "no_eligible_model")
        self.retries.request()
        self.fallbacks.request()
        attempts, todo, again = 0, list(pool), []
        rounds = 0
        while attempts < self.max_attempts:
            if not todo:
                if not again:
                    break
                wait = max(backoff(rounds, self.rng), min(w for _, w in again))
                rounds += 1
                todo, again = [m for m, _ in again], []
                if not await sleep_within(wait, call.deadline):
                    break
            m = todo.pop(0)
            if time.monotonic() >= call.deadline:
                raise GatewayError(504, "deadline")
            if not m.breaker.allow():
                trace.append({"model": m.name, "outcome": "breaker_open"})
                continue
            if not m.bulkhead.try_enter():
                m.breaker.release()
                trace.append({"model": m.name, "outcome": "bulkhead_full"})
                continue
            if attempts and not (self.retries if rounds else self.fallbacks).take():
                m.bulkhead.leave()
                m.breaker.release()
                trace.append({"model": m.name, "outcome": "retry_budget_empty"})
                break
            attempts += 1
            got = False
            gen = self._attempt(call, m, attempts, trace)
            try:
                async for d in gen:
                    got = True
                    yield d
                return
            except ProviderError as e:
                if got:
                    raise GatewayError(502, "stream_interrupted") from None
                if not e.retryable:
                    raise GatewayError(502 if e.code != "unsupported" else 400,
                                       "provider_rejected") from None
                if e.code not in NO_RETRY_SAME:
                    again.append((m, e.retry_after or 0.0))
            finally:
                await gen.aclose()
        raise GatewayError(503, "all_models_unavailable", retry_after=1)

    async def _reserve(self, rid: str, call: Call, amount: int, meta: dict) -> None:
        ttl = max(0.0, call.deadline - time.monotonic()) + HOLD_GRACE
        fut = self.ledger.submit_reserve(rid, call.tenant, amount, ttl, meta)
        try:
            await asyncio.wrap_future(fut)
        except asyncio.CancelledError:
            # The write may still commit after we are gone: give the money back when it does.
            def undo(f):
                if f.exception() is None:
                    self.ledger.submit_settle(rid, 0, {**meta, "outcome": "cancelled_before_call",
                                                       "cost_micros": 0})
            fut.add_done_callback(undo)
            raise

    async def _attempt(self, call: Call, m: Model, n: int,
                       trace: list[dict]) -> AsyncIterator[Delta]:
        """Caller has passed breaker.allow() and bulkhead.try_enter()."""
        rid, started, t0 = str(uuid.uuid4()), time.time(), time.monotonic()
        req, price = call.req, m.price(self.book, started)
        span = self.tel.span(f"chat {m.name}", call.span, gen_ai__operation__name="chat",
                             gen_ai__provider__name=m.vendor, gen_ai__request__model=m.name,
                             gen_ai__request__max_tokens=req.max_tokens, gateway__attempt=n)
        tin = self.estimate(req, m)
        meta = {"attempt_id": rid, "request_id": call.request_id, "ordinal": n, "model": m.name,
                "tenant": call.tenant, "app": call.app, "started_at": started,
                "price_version": price.version if price else None}
        try:
            if price is None:
                raise GatewayError(503, "price_changed")
            # BudgetExceeded and Unavailable propagate: no provider call without a hold
            hold = price.cost(tin, req.max_tokens)
            await self._reserve(rid, call, hold, meta)
        except BaseException as e:
            m.breaker.release()
            m.bulkhead.leave()
            self.tel.end(span, type(e).__name__)
            raise
        call.model = m.name
        self.inflight += 1
        # stop unknown until proven otherwise
        outcome, healthy, usage, finish = "cancelled", None, None, None
        out_est, out_chars, content, first_at = 0, 0, False, None
        stream = m.provider.stream(req)
        try:
            while True:
                left = call.deadline - time.monotonic()
                stage = m.idle_timeout if content else m.ttft_timeout - (time.monotonic() - t0)
                if left <= 0:
                    raise GatewayError(504, "deadline")
                try:
                    async with asyncio.timeout(max(0.0, min(left, stage))):
                        d = await anext(stream)
                except StopAsyncIteration:
                    if not content:
                        raise ProviderError("empty", True) from None
                    break
                except TimeoutError:
                    if left <= stage:
                        raise GatewayError(504, "deadline") from None
                    raise ProviderError("timeout", True) from None
                if d.usage:
                    usage = d.usage
                if d.finish:
                    finish = d.finish
                piece = d.text
                for t in d.tool_calls or ():
                    piece += "".join(t["function"].values())
                if piece:
                    if not content:
                        content, first_at = True, time.time()
                        if self.adaptive:
                            self.adaptive.observe(m.name, time.monotonic() - t0, self.inflight)
                        self.tel.ttft.labels(m.name).observe(time.monotonic() - t0)
                    out_chars += len(piece)
                    out_est += m.estimate(piece)
                    if out_chars > req.max_tokens * 32 + 65_536:
                        raise ProviderError("oversize", True)
                if d.text or d.tool_calls:
                    yield Delta(d.text, d.tool_calls)
            outcome, healthy = "ok", True
            yield Delta(finish=finish or "stop")
        except ProviderError as e:
            outcome, healthy = e.code, False if e.retryable else None
            raise
        except GatewayError as e:
            outcome, healthy = e.code, False
            raise
        finally:
            cost, src, tin_c, tout, cached, recon = self._bill(
                m, price, req, tin, out_est, usage, outcome, content, hold)
            row = {**meta, "first_content_at": first_at, "ended_at": time.time(),
                   "outcome": outcome, "input_tokens": tin_c, "output_tokens": tout,
                   "cached_tokens": cached, "usage_source": src, "cost_micros": cost}
            # Enqueue first (synchronous, cannot be cancelled), wait for the commit after.
            fut = self.ledger.submit_settle(rid, cost, row, recon)
            m.bulkhead.leave()
            self.inflight -= 1
            if healthy is None:
                m.breaker.release()
            else:
                m.breaker.record(healthy)
            if healthy is False and not content and self.adaptive:
                self.adaptive.observe(m.name, 0, self.inflight, ok=False)
            trace.append(row)
            self.tel.attempts.labels(m.name, outcome).inc()
            self.tel.end(span, None if outcome == "ok" else outcome, gateway__outcome=outcome,
                         gen_ai__usage__input_tokens=tin_c, gen_ai__usage__output_tokens=tout,
                         gateway__cost_micros=cost, gateway__usage_source=src,
                         gen_ai__response__model=m.name)
            with suppress(Exception):
                await stream.aclose()
            with suppress(Exception):  # a failed settle leaves the hold for the sweeper
                await asyncio.wrap_future(fut)

    def _bill(self, m, price, req, tin, out_est, usage: Usage | None, outcome, content, hold):
        """(cost, source, input, output, cached, reconciliation reason)."""
        recon = None
        if usage is not None:
            # A token covers at least one byte, so more than this is physically implausible.
            ceiling = tokens.count_input(req.texts(), len(req.messages)) + 4096
            if usage.input <= ceiling and usage.output <= req.max_tokens * 2 + 64 \
                    and usage.cached <= usage.input:
                return (price.cost(usage.input, usage.output, usage.cached), "provider",
                        usage.input, usage.output, usage.cached, None)
            recon = "implausible_usage"
        if outcome in NOT_BILLED and not content:
            return 0, "estimated", 0, 0, 0, recon
        # Failed or cut off: the provider may still bill the input, so charge the estimate.
        tout = min(req.max_tokens, out_est)
        if outcome == "ok":
            recon = recon or "missing_usage"
        elif content or outcome in ("timeout", "deadline", "cancelled"):
            recon = recon or "unknown_usage"
        return min(hold, price.cost(tin, tout)), "estimated", tin, tout, 0, recon
