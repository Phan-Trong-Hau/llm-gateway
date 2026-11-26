"""python -m fakeprovider.server --port 9210 --scenario 'ttft=50;n=20;itl=5'

PUT /scenario changes behaviour at run time (chaos). GET /log returns request metadata."""

import argparse
import asyncio
import hashlib
import json
from collections import deque

import uvicorn

from fakeprovider.core import frames, parse, plan


class Fakes:
    def __init__(self, scenario: str = ""):
        self.scenario = parse(scenario)
        self.log: deque = deque(maxlen=1000)
        self.active = self.peak = self.total = self.aborted = 0
        self.sem: asyncio.Semaphore | None = None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                m = await receive()
                await send({"type": m["type"] + ".complete"})
                if m["type"] == "lifespan.shutdown":
                    return
        body, more = b"", True
        while more:
            m = await receive()
            body, more = body + m.get("body", b""), m.get("more_body", False)
        path = scope["path"]
        if path == "/scenario":
            self.scenario, self.sem = parse(body.decode()), None
            return await self.json(send, 200, {"ok": True})
        if path == "/stats":
            return await self.json(send, 200, {"total": self.total, "active": self.active,
                                               "peak": self.peak, "aborted": self.aborted})
        if path == "/log":
            return await self.json(send, 200, list(self.log))
        self.total += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        done = False
        try:
            sc = dict(self.scenario)
            model = str(json.loads(body).get("model", ""))
            if model.startswith("fake:"):
                sc.update(parse(model))
            p = plan(sc, body)
            self.log.append({"sha": hashlib.sha256(body).hexdigest()[:16], "bytes": len(body),
                             "auth": any(k == b"authorization" for k, _ in scope["headers"])})
            if "cap" in sc:
                if self.sem is None:
                    self.sem = asyncio.Semaphore(sc["cap"])
                async with self.sem:
                    done = await self.reply(p, body, receive, send)
            else:
                done = await self.reply(p, body, receive, send)
        finally:
            self.active -= 1
            self.aborted += not done
        return None

    async def json(self, send, status, d, headers=()):
        b = json.dumps(d).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), *headers]})
        await send({"type": "http.response.body", "body": b})

    async def reply(self, p, body, receive, send) -> bool:
        gone = asyncio.create_task(receive())
        try:
            if p.get("hang"):
                await gone
                return False
            if p.get("status", 200) != 200:
                h = [(b"retry-after", str(p["retry_after"]).encode())] if "retry_after" in p else ()
                await self.json(send, p["status"], {"error": {"message": "SECRET-BODY"}}, h)
                return True
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream")]})
            for wait, b in frames(p, body):
                if wait:
                    await asyncio.wait({gone}, timeout=wait)
                if gone.done():
                    return False
                if b == b"":
                    raise ConnectionError("scripted cut")  # uvicorn drops the connection
                await send({"type": "http.response.body", "body": b, "more_body": True})
                if p.get("bytes"):
                    await asyncio.sleep(0)
            await send({"type": "http.response.body", "body": b""})
            return True
        finally:
            gone.cancel()


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, default=9210)
    a.add_argument("--scenario", default="")
    o = a.parse_args()
    uvicorn.run(Fakes(o.scenario), host="127.0.0.1", port=o.port, loop="uvloop",
                http="httptools", access_log=False, log_level="critical", backlog=2048)
