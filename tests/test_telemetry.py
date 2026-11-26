import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from gateway.providers import Delta, Fake, Usage
from gateway.telemetry import TailSampler, Telemetry, safe_attrs
from tests.helpers import DOWN, URL, M, body, client, services


def setup(ledger, *models, **kw):
    exp = InMemorySpanExporter()
    tel = Telemetry(SimpleSpanProcessor(exp))
    return exp, services(ledger, *models, engine_kw={"telemetry": tel}, **kw)


async def test_every_stage_and_attempt_in_one_trace(ledger):
    exp, sv = setup(ledger, M("a", Fake(DOWN)), M("b", Fake("x", Delta(usage=Usage(3, 1)))))
    sv.engine.models[1].in_price = 2_000_000
    async with client(sv) as c:
        tp = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
        assert (await c.post(URL, json=body(), headers={"traceparent": tp})).status_code == 200
    spans = exp.get_finished_spans()
    assert {s.name for s in spans} == {"gateway.chat", "limits", "pii", "queue", "chat a", "chat b"}
    assert {s.context.trace_id for s in spans} == {int("a" * 32, 16)}
    by = {s.name: s for s in spans}
    assert by["chat a"].attributes["error.type"] == "unavailable"
    assert by["chat b"].attributes["gen_ai.usage.input_tokens"] == 3
    assert by["chat b"].attributes["gen_ai.operation.name"] == "chat"
    root = by["gateway.chat"]
    assert all(s.parent.span_id == root.context.span_id for s in spans if s is not root)


@pytest.mark.parametrize("kind", ["auth", "invalid", "budget", "provider", "cut", "internal"])
async def test_errors_also_have_a_complete_root(ledger, kind):
    script = {"provider": [DOWN], "cut": ["x", DOWN], "internal": [RuntimeError("sekret")]}
    exp, sv = setup(ledger, M("a", Fake(*script.get(kind, ["x"]))))
    if kind == "budget":
        ledger.reserve("all", "t", 10_000_000)
    async with client(sv) as c:
        h = {"Authorization": "Bearer bad"} if kind == "auth" else {}
        r = await c.post(URL, json={"messages": []} if kind == "invalid" else body(), headers=h)
        assert r.status_code >= 400 and "sekret" not in r.text
    root = [s for s in exp.get_finished_spans() if s.name == "gateway.chat"]
    assert len(root) == 1 and not root[0].status.is_ok


async def test_nothing_sensitive_in_spans_logs_metrics_or_events(ledger, caplog):
    import json

    from gateway.events import Outbox
    caplog.set_level("DEBUG")
    exp, sv = setup(ledger, M("a", Fake("TRALOI-MAT", DOWN)), outbox=Outbox(ledger.db))
    async with client(sv) as c:
        await c.post(URL, json=body("CAUHOI-MAT 0912345678 a@b.vn"),
                     headers={"X-Subject-Id": "CHUTHE", "baggage": "x=BAGGAGE"})
    await sv.drain()
    from prometheus_client import generate_latest
    with ledger.tx() as db:
        events = json.dumps(db.execute("SELECT * FROM outbox").fetchall())
    blob = "".join(s.to_json() for s in exp.get_finished_spans()) + events \
        + generate_latest(sv.tel.registry).decode() \
        + "".join(r.getMessage() for r in caplog.records if r.name.startswith("gateway"))
    for secret in ("CAUHOI", "TRALOI", "0912345678", "a@b.vn", "CHUTHE", "BAGGAGE", "Bearer"):
        assert secret not in blob


def test_attribute_allowlist():
    with pytest.raises(ValueError):
        safe_attrs({"gen_ai.prompt": "x"})


def test_tail_sampling_keeps_errors_and_bounds_memory():
    exp = InMemorySpanExporter()
    ts = TailSampler(SimpleSpanProcessor(exp), ratio=0.0, slow_s=99, max_traces=50)
    tel = Telemetry(ts)
    for i in range(100):
        root = tel.span("r")
        tel.end(tel.span("child", root), "boom" if i == 7 else None)
        tel.end(root)
    assert ts.kept == 1 and ts.dropped == 99 and len(exp.get_finished_spans()) == 2
    open_ = [tel.span("r") for _ in range(200)]
    for r in open_:
        tel.end(tel.span("child", r))
    assert len(ts.buf) <= 50 and ts.evicted == 150


async def test_metric_labels_are_bounded(ledger):
    from prometheus_client import generate_latest
    exp, sv = setup(ledger, M("a", Fake("x")))
    async with client(sv) as c:
        for i in range(30):
            await c.post(URL, json=body(model=f"evil-{i}"))
            await c.post(f"/v1/x{i}")
    text = generate_latest(sv.tel.registry).decode()
    assert "evil" not in text and text.count("gateway_requests_total{") == 1


async def test_metrics_endpoint_is_closed_by_default(ledger):
    _, sv = setup(ledger, M("a", Fake("x")))
    async with client(sv) as c:
        assert (await c.get("/metrics")).status_code == 404
        sv.metrics_token = "tok"
        assert (await c.get("/metrics")).status_code == 404
        r = await c.get("/metrics", headers={"Authorization": "Bearer tok"})
        assert r.status_code == 200 and "gateway_state" in r.text
