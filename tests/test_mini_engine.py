"""Adapter for mini-inference-engine (sibling repo). Wire fixtures are copied from the engine's
real SSE output (server/app.py there); the live test runs only when MINI_ENGINE_URL is set."""

import json
import os
import time

import httpx
import pytest

from gateway.engine import Call, Engine, Model
from gateway.ledger import Ledger
from gateway.providers import Fake, MiniEngine, ProviderError
from gateway.providers.mini_engine import CAPS
from gateway.server.build import build_model
from gateway.types import ModelRequest, Usage

MSG = [{"role": "user", "content": "hi"}]


def sse(*events, done=True):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + (
        "data: [DONE]\n\n" if done else "")


# shape of the engine's stream: role chunk, content chunks, finish chunk, usage chunk
OK = sse({"id": "c", "object": "chat.completion.chunk",
          "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
         {"choices": [{"index": 0, "delta": {"content": "xin"}, "finish_reason": None}]},
         {"choices": [{"index": 0, "delta": {"content": " chào"}, "finish_reason": None}]},
         {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]},
         {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2,
                                   "total_tokens": 11}})


def client(text, status=200, seen=None, headers=None):
    def h(r):
        if seen is not None:
            seen.append(r)
        return httpx.Response(status, content=text.encode(), headers=headers)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


async def collect(p, **k):
    return [d async for d in p.stream(ModelRequest([dict(m) for m in MSG], 5, **k))]


async def test_text_usage_finish():
    seen = []
    ds = await collect(MiniEngine("http://e/v1", "Qwen/Qwen2.5-0.5B-Instruct",
                                  client(OK, seen=seen)), params={"temperature": 0.0})
    assert "".join(d.text for d in ds) == "xin chào"
    assert [d.finish for d in ds if d.finish] == ["length"]
    assert [d.usage for d in ds if d.usage] == [Usage(9, 2, 0)]
    b = json.loads(seen[0].content)
    # only fields the engine accepts (it answers unknown ones with 400)
    assert set(b) == {"model", "messages", "max_tokens", "stream", "stream_options",
                      "temperature"}
    assert str(seen[0].url) == "http://e/v1/chat/completions"
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(("status", "code", "retry"), [
    (429, "rate_limited", True), (503, "unavailable", True), (400, "rejected", False)])
async def test_errors(status, code, retry):
    p = MiniEngine("http://e/v1", "m", client('{"error": {"message": "prompt..."}}', status,
                                              headers={"retry-after": "2"}))
    with pytest.raises(ProviderError) as ei:
        await collect(p)
    assert ei.value.code == code and ei.value.retryable is retry
    if status == 429:
        assert ei.value.retry_after == 2.0


async def test_truncated_stream_is_an_error():
    cut = OK[:OK.index('"length"')]  # engine died before the finish chunk
    with pytest.raises(ProviderError, match="truncated_stream|bad_payload"):
        await collect(MiniEngine("http://e/v1", "m", client(cut)))


@pytest.mark.parametrize("kw", [
    {"tools": [{"type": "function", "function": {"name": "f", "parameters": {}}}]},
    {"response_format": {"type": "json_object"}},
    {"params": {"presence_penalty": 1.0}},
    {"tool_choice": "required"}])
async def test_unsupported_is_refused_before_sending(kw):
    seen = []
    with pytest.raises(ProviderError) as ei:
        await collect(MiniEngine("http://e/v1", "m", client(OK, seen=seen)), **kw)
    assert ei.value.code == "unsupported" and not ei.value.retryable and seen == []


def test_build_model_kind():
    m = build_model({"name": "mie", "kind": "mini_engine", "base_url": "http://127.0.0.1:8000/v1",
                     "local": True, "model": "Qwen/Qwen2.5-0.5B-Instruct", "quality": 0.4})
    assert isinstance(m.provider, MiniEngine) and m.caps == CAPS and m.local
    assert "tools" not in m.caps and "json_schema" not in m.caps


@pytest.fixture
def ledger(tmp_path):
    led = Ledger(str(tmp_path / "l.db"))
    led.fund("1", "t", 10_000_000)
    return led


def M(name, p, **k):
    return Model(name, p, 0.9, 1_000_000, 1_000_000, **k)


@pytest.mark.parametrize("status", [429, 503])
async def test_gateway_falls_back_when_engine_overloaded(ledger, status):
    eng = MiniEngine("http://e/v1", "m", client("{}", status, headers={"retry-after": "1"}))
    other = Fake("ok")
    e = Engine([M("engine", eng, caps=CAPS), M("other", other)], ledger)
    tr = []
    call = Call("t", ModelRequest([dict(m) for m in MSG], 5), 0.5, False, time.monotonic() + 5)
    got = [d.text async for d in e.run(call, tr) if d.text]
    assert got == ["ok"] and other.calls == 1
    assert [t["outcome"] for t in tr][-1] == "ok"
    assert tr[0]["outcome"] in ("rate_limited", "unavailable")


async def test_engine_down_falls_back(ledger):
    def h(r):
        raise httpx.ConnectError("refused")
    eng = MiniEngine("http://e/v1", "m", httpx.AsyncClient(transport=httpx.MockTransport(h)))
    other = Fake("ok")
    e = Engine([M("engine", eng, caps=CAPS), M("other", other)], ledger)
    call = Call("t", ModelRequest([dict(m) for m in MSG], 5), 0.5, False, time.monotonic() + 5)
    assert [d.text async for d in e.run(call, []) if d.text] == ["ok"]


@pytest.mark.skipif(not os.environ.get("MINI_ENGINE_URL"), reason="set MINI_ENGINE_URL")
async def test_live_engine():
    p = MiniEngine(os.environ["MINI_ENGINE_URL"], "Qwen/Qwen2.5-0.5B-Instruct")
    ds = await collect(p, params={"temperature": 0.0})
    assert "".join(d.text for d in ds) and any(d.usage for d in ds)
