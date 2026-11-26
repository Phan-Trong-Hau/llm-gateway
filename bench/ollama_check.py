"""Real Ollama through the whole gateway: text, stream, tool call, JSON schema, usage, disconnect."""

import asyncio
import json
import pathlib
import tempfile
import time

from gateway.auth import App
from gateway.engine import ALL_CAPS
from gateway.providers import Ollama
from tests.helpers import M, body, clean, client, new_ledger, services, until

MODEL = "qwen3:4b-instruct-2507-q4_K_M"
TOOL = [{"type": "function", "function": {"name": "get_weather", "description": "Thời tiết",
         "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                        "required": ["city"]}}}]


async def main():
    out = {"model": MODEL}
    with tempfile.TemporaryDirectory() as d:
        led = new_ledger(pathlib.Path(d), 10**9)
        m = M("q", Ollama("http://127.0.0.1:11434", MODEL), local=True,
              caps=ALL_CAPS - {"tool_choice"}, ttft_timeout=90)
        sv = services(led, m, app=App("t", local_only=True, rate=1e5, burst=1e5))
        url = "/v1/chat/completions"
        async with client(sv, timeout=120) as c:
            t = time.monotonic()
            r = await c.post(url, json=body("Trả lời một từ: thủ đô Việt Nam?", temperature=0))
            out["text"] = {**r.json()["usage"], "answer": r.json()["choices"][0]["message"],
                           "s": round(time.monotonic() - t, 2)}
            r = await c.post(url, json=body("Đếm từ 1 đến 5.", stream=True, max_tokens=40,
                                            stream_options={"include_usage": True}))
            out["stream"] = {"chunks": r.text.count("data: {"), "done": "[DONE]" in r.text}
            r = await c.post(url, json=body("Thời tiết Hà Nội? Dùng công cụ.", tools=TOOL,
                                            temperature=0))
            ch = r.json()["choices"][0]
            out["tool"] = {"finish": ch["finish_reason"],
                           "calls": ch["message"].get("tool_calls")}
            schema = {"type": "object", "properties": {"name": {"type": "string"},
                      "age": {"type": "integer"}}, "required": ["name", "age"]}
            r = await c.post(url, json=body("Lan 20 tuổi. Trả JSON.", temperature=0,
                             response_format={"type": "json_schema", "json_schema": {
                                 "name": "p", "schema": schema}}))
            out["schema"] = json.loads(r.json()["choices"][0]["message"]["content"])
            r = await c.post(url, json=body("x", tools=TOOL, tool_choice="required"))
            out["tool_choice_required"] = [r.status_code, r.json()["error"]["code"]]
            t = asyncio.create_task(c.post(url, json=body("Viết bài luận dài.", stream=True)))
            await asyncio.sleep(1.5)
            t.cancel()
            await until(lambda: not sv.tasks, 10)
        clean(led)
        out["ledger"] = {k: led.balance(f"{k}:t") for k in ("avail", "held", "spend")}
        led.db.close()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    pathlib.Path("bench/results/ollama.json").write_text(json.dumps(out, ensure_ascii=False,
                                                                    indent=1))


asyncio.run(main())
