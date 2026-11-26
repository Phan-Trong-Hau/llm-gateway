"""One real run of the agent with local Ollama on in-process traffic where model `a` fails."""

import asyncio
import json
import pathlib
import tempfile

from agent import ollama_writer, run
from gateway.events import Outbox
from gateway.policy import Store
from gateway.providers import Fake
from tests.helpers import DOWN, URL, M, body, client, new_ledger, services


async def main():
    with tempfile.TemporaryDirectory() as d:
        led = new_ledger(pathlib.Path(d))
        sv = services(led, M("a", Fake(DOWN)), M("b", Fake("x"), price=2_000_000),
                      outbox=Outbox(led.db))
        async with client(sv) as c:
            for i in range(30):
                await c.post(URL, json=body(f"q{i}"))
        await sv.drain()
        store = Store(led.db, b"k" * 32, {"a": {"local": False, "priced": True},
                                          "b": {"local": False, "priced": True}})
        r = run(led.path, store, {"default": "a"}, ollama_writer())
        if r.get("draft_version"):
            r["draft_state"] = store.get(r["draft_version"])["state"]
        led.db.close()
    pathlib.Path("agent/run_demo.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
    print(json.dumps(r, ensure_ascii=False))


asyncio.run(main())
