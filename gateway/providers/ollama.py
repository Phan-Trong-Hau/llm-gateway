"""Ollama native /api/chat: NDJSON, object tool arguments, `format` for structured output."""

import json

from gateway.providers.base import (
    finish_reading,
    loads,
    make_client,
    nonneg,
    normalise,
    open_stream,
)
from gateway.types import Delta, ModelRequest, ProviderError, Usage

MAX_LINE = 1 << 20


class Ollama:
    def __init__(self, base_url: str, model: str, client=None):
        self.url, self.model = base_url.rstrip("/") + "/api/chat", model
        self.client = client or make_client(allow_private=True)

    def body(self, req: ModelRequest) -> dict:
        msgs, names = [], {}
        for m in req.messages:
            o = {"role": m["role"], "content": m.get("content") or ""}
            if m.get("tool_calls"):
                o["tool_calls"] = [{"function": {
                    "name": t["function"]["name"],
                    "arguments": json.loads(t["function"]["arguments"] or "{}")}}
                    for t in m["tool_calls"]]
                names.update({t["id"]: t["function"]["name"] for t in m["tool_calls"]})
            if m["role"] == "tool":
                o["tool_name"] = names.get(m["tool_call_id"], "")
            msgs.append(o)
        p = dict(req.params)
        opt = {"num_predict": req.max_tokens}
        if "stop" in p:
            s = p.pop("stop")
            opt["stop"] = [s] if isinstance(s, str) else s
        for k in ("temperature", "top_p", "seed"):
            if k in p:
                opt[k] = p.pop(k)
        if p or req.tool_choice not in (None, "auto", "none"):
            raise ProviderError("unsupported", False)
        b: dict = {"model": self.model, "messages": msgs, "stream": True, "options": opt}
        if req.tools and req.tool_choice != "none":
            b["tools"] = req.tools
        rf = req.response_format
        if rf and rf["type"] == "json_object":
            b["format"] = "json"
        elif rf and rf["type"] == "json_schema":
            b["format"] = rf["json_schema"]["schema"]
        return b

    async def stream(self, req: ModelRequest):
        buf, calls = b"", 0
        try:
            async with open_stream(self.client, self.url, self.body(req), {}) as r:
                chunks = r.aiter_bytes()
                async for raw in chunks:
                    buf += raw
                    *lines, buf = buf.split(b"\n")
                    if len(buf) > MAX_LINE:
                        raise ProviderError("bad_payload", True)
                    for line in lines:
                        if not line.strip():
                            continue
                        d = loads(line.decode())
                        if d.get("error"):
                            raise ProviderError("unavailable", True)
                        m = d.get("message") or {}
                        tcs = []
                        for t in m.get("tool_calls") or []:
                            f = t["function"]
                            tcs.append({"index": calls, "id": f"call_{calls}", "type": "function",
                                        "function": {"name": f["name"], "arguments": json.dumps(
                                            f.get("arguments") or {}, ensure_ascii=False)}})
                            calls += 1
                        if m.get("content") or tcs:
                            yield Delta(m.get("content") or "", tcs or None)
                        if d.get("done"):
                            if d.get("eval_count") is not None:
                                yield Delta(usage=Usage(
                                    nonneg(d.get("prompt_eval_count", 0)),
                                    nonneg(d["eval_count"]),
                                    nonneg(d.get("prompt_eval_cached_count") or 0)))
                            why = d.get("done_reason")
                            yield Delta(finish="tool_calls" if calls else
                                        "length" if why == "length" else "stop")
                            await finish_reading(chunks)
                            return
            raise ProviderError("truncated_stream", True)
        except ProviderError:
            raise
        except Exception as e:  # noqa: BLE001 - normalised
            raise normalise(e) from None
