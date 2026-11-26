"""Internal types: the anti-corruption layer between provider dialects and the gateway."""

from dataclasses import dataclass, field


class ProviderError(Exception):
    """Normalised provider failure. code is a fixed vocabulary, never provider text."""

    def __init__(self, code: str, retryable: bool, retry_after: float | None = None):
        super().__init__(code)
        self.code, self.retryable, self.retry_after = code, retryable, retry_after


class GatewayError(Exception):
    def __init__(self, status: int, code: str, retry_after: float | None = None):
        super().__init__(code)
        self.status, self.code, self.retry_after = status, code, retry_after


@dataclass(frozen=True)
class Usage:
    input: int
    output: int
    cached: int = 0


@dataclass
class Delta:
    """One increment. tool_calls uses the OpenAI delta shape (index, id, function)."""

    text: str = ""
    tool_calls: list[dict] | None = None
    finish: str | None = None
    usage: Usage | None = None


@dataclass
class ModelRequest:
    messages: list[dict]
    max_tokens: int
    params: dict = field(default_factory=dict)  # temperature, top_p, stop, seed
    tools: list[dict] | None = None
    tool_choice: object = None
    response_format: dict | None = None

    def needs(self) -> set[str]:
        need = set(self.params)
        if self.tools or any(m["role"] == "tool" or m.get("tool_calls") for m in self.messages):
            need.add("tools")
        if self.tool_choice not in (None, "auto", "none"):
            need.add("tool_choice")
        if self.response_format and self.response_format["type"] != "text":
            need.add(self.response_format["type"])
        return need

    def texts(self) -> list[str]:
        """Everything that becomes input tokens."""
        import json
        out = []
        for m in self.messages:
            out.append(m.get("content") or "")
            if m.get("tool_calls"):
                out.append(json.dumps(m["tool_calls"], ensure_ascii=False))
        if self.tools:
            out.append(json.dumps(self.tools, ensure_ascii=False))
        if self.response_format:
            out.append(json.dumps(self.response_format, ensure_ascii=False))
        return out
