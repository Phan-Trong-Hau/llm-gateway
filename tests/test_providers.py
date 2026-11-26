"""Contract tests. Anthropic is exercised only against fixtures shaped like its documented API;
it has never been run against the real service in this project."""

import json
import socket

import httpx
import pytest

from gateway.providers import Anthropic, Ollama, OpenAICompatible, ProviderError
from gateway.providers.base import BlockedAddress, GuardedBackend, check_ip, check_url, retry_after
from gateway.types import ModelRequest, Usage
from tests.helpers import MSG

TOOLS = [{"type": "function", "function": {"name": "f", "description": "d",
                                           "parameters": {"type": "object"}}}]


def transport(text, status=200, seen=None, headers=None):
    def h(r):
        if seen is not None:
            seen.append(r)
        return httpx.Response(status, content=text.encode(), headers=headers)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


def oai(*events, done=True):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + (
        "data: [DONE]\n\n" if done else "")


OAI_OK = oai({"choices": [{"delta": {"content": "xin"}}]},
             {"choices": [{"delta": {}, "finish_reason": "stop"}]},
             {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 1,
                                       "prompt_tokens_details": {"cached_tokens": 4}}})
OAI_TOOL = oai(
    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {
        "name": "f", "arguments": ""}}]}}]},
    {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"a"'}}]}}]},
    {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ":1}"}}]}}]},
    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 1}})


def ant(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


START = {"type": "message_start", "message": {"usage": {
    "input_tokens": 5, "cache_read_input_tokens": 4, "output_tokens": 1}}}
STOP = {"type": "message_stop"}
ANT_OK = ant(START, {"type": "ping"},
             {"type": "content_block_start", "index": 0, "content_block": {"type": "text",
                                                                           "text": ""}},
             {"type": "content_block_delta", "index": 0,
              "delta": {"type": "text_delta", "text": "xin"}},
             {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
              "usage": {"output_tokens": 1}}, STOP)
ANT_TOOL = ant(START, {"type": "content_block_start", "index": 1, "content_block": {
    "type": "tool_use", "id": "c1", "name": "f", "input": {}}},
    {"type": "content_block_delta", "index": 1,
     "delta": {"type": "input_json_delta", "partial_json": '{"a"'}},
    {"type": "content_block_delta", "index": 1,
     "delta": {"type": "input_json_delta", "partial_json": ":1}"}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
     "usage": {"output_tokens": 1}}, STOP)


def oll(*lines):
    return "".join(json.dumps(x) + "\n" for x in lines)


OLL_OK = oll({"message": {"content": "xin"}, "done": False},
             {"message": {"content": ""}, "done": True, "done_reason": "stop",
              "prompt_eval_count": 9, "eval_count": 1, "prompt_eval_cached_count": 4})
OLL_TOOL = oll({"message": {"content": "", "tool_calls": [{"function": {
    "name": "f", "arguments": {"a": 1}}}]}, "done": False},
    {"message": {}, "done": True, "done_reason": "stop", "prompt_eval_count": 9,
     "eval_count": 1})


def make(kind, client):
    if kind == "openai":
        return OpenAICompatible("http://x/v1", "m", "sekret", client)
    if kind == "anthropic":
        return Anthropic("http://x", "m", "sekret", client)
    return Ollama("http://x", "m", client)


OK = {"openai": OAI_OK, "anthropic": ANT_OK, "ollama": OLL_OK}
TOOL = {"openai": OAI_TOOL, "anthropic": ANT_TOOL, "ollama": OLL_TOOL}
KINDS = list(OK)


async def collect(p, **k):
    return [d async for d in p.stream(ModelRequest([dict(m) for m in MSG], 5, **k))]


@pytest.mark.parametrize("kind", KINDS)
async def test_contract_text(kind):
    ds = await collect(make(kind, transport(OK[kind])))
    assert "".join(d.text for d in ds) == "xin"
    assert [d.finish for d in ds if d.finish] == ["stop"]
    assert [d.usage for d in ds if d.usage] == [Usage(9, 1, 4)]


@pytest.mark.parametrize("kind", KINDS)
async def test_contract_tool_calls(kind):
    ds = await collect(make(kind, transport(TOOL[kind])), tools=TOOLS)
    parts = [t for d in ds for t in d.tool_calls or ()]
    assert parts[0]["function"]["name"] == "f" and parts[0]["id"]
    assert all(t["index"] == 0 for t in parts)
    assert json.loads("".join(t["function"].get("arguments", "") for t in parts)) == {"a": 1}
    assert [d.finish for d in ds if d.finish] == ["tool_calls"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("status,code,retry", [
    (400, "rejected", False), (401, "auth", True), (404, "rejected", False),
    (429, "rate_limited", True), (500, "unavailable", True), (529, "unavailable", True),
    (302, "redirect_blocked", True)])
async def test_contract_errors_never_carry_the_body(kind, status, code, retry):
    with pytest.raises(ProviderError) as e:
        await collect(make(kind, transport("sekret body", status,
                                           headers={"location": "http://169.254.169.254/"})))
    assert (e.value.code, e.value.retryable) == (code, retry)
    assert "sekret" not in repr(e.value) and e.value.__cause__ is None


@pytest.mark.parametrize("kind", KINDS)
async def test_contract_truncation_at_every_byte(kind):
    """A cut at any byte is either complete or an error, never a silent short answer."""
    full = OK[kind].encode()
    for i in range(len(full)):
        tr = httpx.MockTransport(lambda r, i=i: httpx.Response(200, content=full[:i]))
        try:
            ds = await collect(make(kind, httpx.AsyncClient(transport=tr)))
        except ProviderError as e:
            assert e.code in ("truncated_stream", "bad_payload")
        else:
            assert "".join(d.text for d in ds) == "xin"
            assert any(d.finish for d in ds)


@pytest.mark.parametrize("kind", KINDS)
async def test_key_not_logged(kind, caplog):
    caplog.set_level("DEBUG", logger="gateway")
    with pytest.raises(ProviderError):
        await collect(make(kind, transport("", 500)))
    assert "sekret" not in caplog.text


async def test_error_inside_stream():
    for kind, text in (("openai", oai({"error": {"message": "sekret"}})),
                       ("anthropic", ant({"type": "error", "error": {}})),
                       ("ollama", oll({"error": "sekret"}))):
        with pytest.raises(ProviderError, match="unavailable"):
            await collect(make(kind, transport(text)))


async def test_request_translation():
    conv = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            {"role": "assistant", "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "f", "arguments": '{"a":1}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "r"}]
    req = ModelRequest(conv, 7, {"temperature": 0, "stop": "X"}, TOOLS)
    a = Anthropic("http://x", "m", "k").body(req)
    assert a["system"] == "s" and [m["role"] for m in a["messages"]] == ["user", "assistant",
                                                                        "user"]
    assert a["messages"][1]["content"][0]["input"] == {"a": 1}
    assert a["messages"][2]["content"][0]["tool_use_id"] == "c1"
    assert a["stop_sequences"] == ["X"] and a["tools"][0]["input_schema"] == {"type": "object"}
    o = Ollama("http://x", "m").body(req)
    assert o["messages"][2]["tool_calls"][0]["function"]["arguments"] == {"a": 1}
    assert o["messages"][3]["tool_name"] == "f"
    assert o["options"] == {"num_predict": 7, "stop": ["X"], "temperature": 0}


def test_unsupported_is_refused_not_dropped():
    with pytest.raises(ProviderError, match="unsupported"):
        Anthropic("http://x", "m", "k").body(ModelRequest(MSG, 5, {"seed": 1}))
    with pytest.raises(ProviderError, match="unsupported"):
        Ollama("http://x", "m").body(ModelRequest(MSG, 5, {}, TOOLS, "required"))


def test_structured_output_mapping():
    rf = {"type": "json_schema", "json_schema": {"name": "n", "schema": {"type": "object"}}}
    assert Ollama("http://x", "m").body(ModelRequest(MSG, 5, response_format=rf))["format"] == {
        "type": "object"}
    assert OpenAICompatible("http://x", "m").body(
        ModelRequest(MSG, 5, response_format=rf))["response_format"] == rf


@pytest.mark.parametrize("usage", [{"prompt_tokens": -1, "completion_tokens": 2},
                                   {"prompt_tokens": "9", "completion_tokens": 2}, {"x": 1}])
async def test_bad_usage_ignored(usage):
    ds = await collect(make("openai", transport(oai(
        {"choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": usage}))))
    assert not any(d.usage for d in ds)


def test_retry_after_forms():
    assert retry_after(httpx.Headers({"retry-after": "3"})) == 3
    assert retry_after(httpx.Headers({"retry-after": "junk"})) is None
    assert retry_after(httpx.Headers({"retry-after": "-3"})) is None


BAD = ["http://example.com/v1", "file:///etc/passwd", "gopher://x", "https://u:p@x.com/",
       "https://127.0.0.1/", "https://10.0.0.1/", "https://169.254.169.254/", "https://[::1]/",
       "https://[::ffff:169.254.169.254]/", "https://0.0.0.0/", "https://x.com/?a=1"]


@pytest.mark.parametrize("url", BAD)
def test_bad_public_urls(url):
    with pytest.raises(ValueError):
        check_url(url, allow_private=False)


def test_local_urls_and_metadata():
    assert check_url("http://127.0.0.1:11434/", True) == "http://127.0.0.1:11434"
    with pytest.raises(ValueError):
        check_url("http://169.254.169.254/", True)
    with pytest.raises(BlockedAddress):
        check_ip("8.8.8.8", True)  # "local" must stay local


async def test_dns_answer_is_checked_at_connect(monkeypatch):
    import asyncio
    loop = asyncio.get_running_loop()

    async def rebind(host, port, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
    monkeypatch.setattr(loop, "getaddrinfo", rebind)
    with pytest.raises(BlockedAddress):
        await GuardedBackend(False).connect_tcp("evil.example", 443)
