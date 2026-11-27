"""mini-inference-engine (sibling repo, AIP-03): a self-written OpenAI-compatible server.

Same wire format as OpenAICompatible (SSE, `[DONE]`, `stream_options.include_usage`), but the
engine answers unknown or unsupported fields with 400 (pydantic extra="forbid"). A 400 is
"rejected" (not retryable), which would end the request instead of falling back. So this
adapter refuses those requests up front as "unsupported" — the engine then routes them to a
model that has the capability — and never sends a field the engine would reject.

Overload: the engine's admission queue answers 429 + Retry-After and an engine that is down
answers nothing (connect error) or 503; all three are retryable, so the gateway falls back
while no content byte has been sent (engine.py rules, unchanged).
"""

from gateway.providers.base import make_client
from gateway.providers.openai_compat import OpenAICompatible
from gateway.types import ModelRequest, ProviderError

PARAMS = {"temperature", "top_p", "seed", "stop"}
CAPS = frozenset(PARAMS)


class MiniEngine(OpenAICompatible):
    def __init__(self, base_url: str, model: str, client=None):
        super().__init__(base_url, model, "", client or make_client(allow_private=True))

    def body(self, req: ModelRequest) -> dict:
        extra = set(req.params) - PARAMS
        if extra or req.tools or req.response_format \
                or req.tool_choice not in (None, "auto", "none"):
            raise ProviderError("unsupported", False)
        return {"model": self.model, "messages": req.messages, "max_tokens": req.max_tokens,
                "stream": True, "stream_options": {"include_usage": True}, **req.params}
