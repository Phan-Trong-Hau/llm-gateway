from gateway.providers.base import (
    finish_reading,
    loads,
    make_client,
    nonneg,
    normalise,
    open_stream,
)
from gateway.stream import SSEParser
from gateway.types import Delta, ModelRequest, ProviderError, Usage

FINISH = {"stop", "length", "tool_calls", "content_filter"}


class OpenAICompatible:
    """Any /v1/chat/completions server. base_url is operator config only."""

    def __init__(self, base_url: str, model: str, api_key: str = "", client=None):
        self.url, self.model = base_url.rstrip("/") + "/chat/completions", model
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = client or make_client()

    def body(self, req: ModelRequest) -> dict:
        b = {"model": self.model, "messages": req.messages, "max_tokens": req.max_tokens,
             "stream": True, "stream_options": {"include_usage": True}, **req.params}
        if req.tools:
            b["tools"] = req.tools
            if req.tool_choice is not None:
                b["tool_choice"] = req.tool_choice
        if req.response_format:
            b["response_format"] = req.response_format
        return b

    async def stream(self, req: ModelRequest):
        parser, finished = SSEParser(), False
        try:
            async with open_stream(self.client, self.url, self.body(req), self.headers) as r:
                chunks = r.aiter_bytes()
                async for raw in chunks:
                    for data in parser.feed(raw):
                        if data.strip() == "[DONE]":
                            await finish_reading(chunks)
                            return
                        for d in self.parse(loads(data)):
                            finished = finished or d.finish is not None
                            yield d
            if not finished:
                raise ProviderError("truncated_stream", True)
        except ProviderError:
            raise
        except Exception as e:  # noqa: BLE001 - normalised
            raise normalise(e) from None

    @staticmethod
    def parse(d: dict) -> list[Delta]:
        if d.get("error"):
            raise ProviderError("unavailable", True)
        out = []
        choices = d.get("choices") or []
        if choices:
            c = choices[0]
            delta, fin = c.get("delta") or {}, c.get("finish_reason")
            text, calls = delta.get("content"), delta.get("tool_calls")
            if text is not None and not isinstance(text, str):
                raise ValueError("content")
            if calls:
                calls = [{"index": nonneg(t.get("index", 0)),
                          **({"id": str(t["id"]), "type": "function"} if t.get("id") else {}),
                          "function": {k: str(v) for k, v in (t.get("function") or {}).items()
                                       if k in ("name", "arguments") and v is not None}}
                         for t in calls]
            if text or calls or fin:
                out.append(Delta(text or "", calls or None,
                                 (fin if fin in FINISH else "stop") if fin else None))
        u = d.get("usage")
        if u:
            try:
                det = u.get("prompt_tokens_details") or {}
                out.append(Delta(usage=Usage(nonneg(u["prompt_tokens"]),
                                             nonneg(u["completion_tokens"]),
                                             nonneg(det.get("cached_tokens") or 0))))
            except (KeyError, ValueError):
                pass  # unusable usage: the engine estimates and opens a reconciliation item
        return out
