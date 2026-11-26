"""Traces (OpenTelemetry GenAI names) and metrics. Never put prompt, output, key, or tenant text
in attributes; metric labels only take values from operator configuration."""

import hashlib
import os
from collections import OrderedDict

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.multiprocess import MultiProcessCollector

ALLOWED = {
    "gen_ai.operation.name", "gen_ai.provider.name", "gen_ai.request.model",
    "gen_ai.response.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    "gen_ai.response.finish_reasons", "gen_ai.request.max_tokens", "error.type",
    "gateway.request_id", "gateway.tenant_hash", "gateway.attempt", "gateway.outcome",
    "gateway.cost_micros", "gateway.usage_source", "gateway.queue_wait_ms", "gateway.cache",
    "gateway.pii_count", "gateway.status", "gateway.ttft_ms",
}
BUCKETS = (.005, .01, .02, .05, .1, .2, .5, 1, 2.5, 5, 10, 30, 60)


def safe_attrs(a: dict) -> dict:
    bad = set(a) - ALLOWED
    if bad:
        raise ValueError(f"attribute not on the allowlist: {sorted(bad)}")
    return {k: v for k, v in a.items() if v is not None}


def tenant_hash(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()[:12]


class TailSampler(SpanProcessor):
    """Buffer a trace until its local root ends; keep all errors and slow ones, plus a ratio."""

    def __init__(self, inner: SpanProcessor, ratio: float = 0.05, slow_s: float = 2.0,
                 max_traces: int = 5000):
        self.inner, self.ratio, self.slow, self.max = inner, ratio, slow_s, max_traces
        self.buf: OrderedDict[int, list] = OrderedDict()
        self.kept = self.dropped = self.evicted = 0

    def on_start(self, span, parent_context=None):
        pass

    def on_end(self, span):
        tid = span.context.trace_id
        spans = self.buf.setdefault(tid, [])
        spans.append(span)
        if span.parent is None or span.parent.is_remote:
            del self.buf[tid]
            slow = (span.end_time - span.start_time) / 1e9 >= self.slow
            error = any(s.status.status_code == trace.StatusCode.ERROR for s in spans)
            if error or slow or (tid & 0xFFFFFFFF) / 2**32 < self.ratio:
                self.kept += 1
                for s in spans:
                    self.inner.on_end(s)
            else:
                self.dropped += 1
        elif len(self.buf) > self.max:
            self.buf.popitem(last=False)
            self.evicted += 1

    def shutdown(self):
        self.inner.shutdown()

    def force_flush(self, timeout_millis=30000):
        return self.inner.force_flush(timeout_millis)


class Telemetry:
    def __init__(self, processor: SpanProcessor | None = None):
        self.provider = TracerProvider(resource=Resource({"service.name": "llm-gateway"}),
                                       shutdown_on_exit=False)
        if processor:
            self.provider.add_span_processor(processor)
        self.tracer = self.provider.get_tracer("gateway") if processor else \
            trace.NoOpTracerProvider().get_tracer("gateway")
        self.prop = TraceContextTextMapPropagator()  # no W3C baggage: clients cannot inject it
        r = self.registry = CollectorRegistry()
        self.requests = Counter("gateway_requests", "Requests by outcome class",
                                ["status", "model"], registry=r)
        self.latency = Histogram("gateway_request_seconds", "Total time", ["model"],
                                 buckets=BUCKETS, registry=r)
        self.ttft = Histogram("gateway_ttft_seconds", "Time to first content", ["model"],
                              buckets=BUCKETS, registry=r)
        self.attempts = Counter("gateway_attempts", "Provider attempts", ["model", "outcome"],
                                registry=r)
        self.events = Counter("gateway_internal", "Internal conditions", ["kind"], registry=r)
        self.gauge = Gauge("gateway_state", "Internal state", ["what"], registry=r,
                           multiprocess_mode="livesum")

    def span(self, name: str, parent=None, remote: str | None = None, **attrs):
        ctx = None
        if parent is not None:
            ctx = trace.set_span_in_context(parent)
        elif remote:
            ctx = self.prop.extract({"traceparent": remote})
        return self.tracer.start_span(name, context=ctx, attributes=safe_attrs(
            {k.replace("__", "."): v for k, v in attrs.items()}))

    @staticmethod
    def end(span, error: str | None = None, **attrs):
        for k, v in safe_attrs({k.replace("__", "."): v for k, v in attrs.items()}).items():
            span.set_attribute(k, v)
        if error:
            span.set_attribute("error.type", error)
            span.set_status(trace.StatusCode.ERROR)
        span.end()

    def render(self) -> bytes:
        """Prometheus text; with several worker processes, merged over all of them."""
        if "PROMETHEUS_MULTIPROC_DIR" in os.environ:
            r = CollectorRegistry()
            MultiProcessCollector(r)
            return generate_latest(r)
        return generate_latest(self.registry)

    def shutdown(self):
        self.provider.shutdown()
