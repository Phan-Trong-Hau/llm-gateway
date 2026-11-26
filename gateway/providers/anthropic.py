"""Second provider dialect (Messages API). Contract-tested against recorded-shape fixtures only:
NOT verified against the real service because no paid API is used in this project."""

import json

from gateway.providers.base import loads, make_client, nonneg, normalise, open_stream
from gateway.stream import SSEParser
from gateway.types import Delta, ModelRequest, ProviderError, Usage

FINISH = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length",
          "tool_use": "tool_calls", "refusal": "content_filter"}


class Anthropic:
    def __init__(self, base_url: str, model: str, api_key: str, client=None):
        self.url, self.model = base_url.rstrip("/") + "/v1/messages", model
        self.headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        self.client = client or make_client()

    def body(self, req: ModelRequest) -> dict:
        system = [m["content"] for m in req.messages if m["role"] == "system"]
        msgs: list[dict] = []
        for m in req.messages:
            if m["role"] == "system":
                continue
            if m["role"] == "tool":
                role, part = "user", [{"type": "tool_result", "content": m["content"],
                                       "tool_use_id": m["tool_call_id"]}]
            else:
                role, part = m["role"], []
                if m.get("content"):
                    part.append({"type": "text", "text": m["content"]})
                for t in m.get("tool_calls") or []:
                    part.append({"type": "tool_use", "id": t["id"],
                                 "name": t["function"]["name"],
                                 "input": json.loads(t["function"]["arguments"] or "{}")})
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += part  # this API wants alternating roles
            else:
                msgs.append({"role": role, "content": part})
        b: dict = {"model": self.model, "messages": msgs, "max_tokens": req.max_tokens,
                   "stream": True}
        if system:
            b["system"] = "\n\n".join(system)
        p = dict(req.params)
        if "stop" in p:
            s = p.pop("stop")
            b["stop_sequences"] = [s] if isinstance(s, str) else s
        for k in ("temperature", "top_p"):
            if k in p:
                b[k] = p.pop(k)
        if p or req.response_format:
            raise ProviderError("unsupported", False)  # never drop a parameter silently
        if req.tools and req.tool_choice != "none":
            b["tools"] = [{"name": t["function"]["name"],
                           "description": t["function"].get("description", ""),
                           "input_schema": t["function"].get("parameters",
                                                             {"type": "object"})}
                          for t in req.tools]
            c = req.tool_choice
            if c == "required":
                b["tool_choice"] = {"type": "any"}
            elif isinstance(c, dict):
                b["tool_choice"] = {"type": "tool", "name": c["function"]["name"]}
        return b

    async def stream(self, req: ModelRequest):
        parser, stopped = SSEParser(), False
        tin = cached = tout = 0
        seen_in = seen_out = False
        tools: dict[int, int] = {}
        try:
            async with open_stream(self.client, self.url, self.body(req), self.headers) as r:
                async for raw in r.aiter_bytes():
                    for data in parser.feed(raw):
                        e = loads(data)
                        t = e.get("type")
                        if t == "message_start":
                            u = e["message"].get("usage") or {}
                            if "input_tokens" in u:
                                # this API reports uncached, cache-read and cache-write apart
                                cached = nonneg(u.get("cache_read_input_tokens") or 0)
                                tin = nonneg(u["input_tokens"]) + cached + nonneg(
                                    u.get("cache_creation_input_tokens") or 0)
                                seen_in = True
                        elif t == "content_block_start":
                            b = e["content_block"]
                            if b["type"] == "tool_use":
                                tools[e["index"]] = len(tools)
                                yield Delta(tool_calls=[{
                                    "index": tools[e["index"]], "id": b["id"],
                                    "type": "function",
                                    "function": {"name": b["name"], "arguments": ""}}])
                        elif t == "content_block_delta":
                            d = e["delta"]
                            if d["type"] == "text_delta" and d["text"]:
                                yield Delta(d["text"])
                            elif d["type"] == "input_json_delta":
                                yield Delta(tool_calls=[{
                                    "index": tools[e["index"]],
                                    "function": {"arguments": d["partial_json"]}}])
                        elif t == "message_delta":
                            u = e.get("usage") or {}
                            if "output_tokens" in u:
                                tout, seen_out = nonneg(u["output_tokens"]), True
                            why = e["delta"].get("stop_reason")
                            if why:
                                yield Delta(finish=FINISH.get(why, "stop"))
                        elif t == "message_stop":
                            stopped = True
                            if seen_in and seen_out:
                                yield Delta(usage=Usage(tin, tout, cached))
                            return
                        elif t == "error":
                            raise ProviderError("unavailable", True)
            if not stopped:
                raise ProviderError("truncated_stream", True)
        except ProviderError:
            raise
        except Exception as e:  # noqa: BLE001 - normalised
            raise normalise(e) from None
