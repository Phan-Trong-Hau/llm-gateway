import asyncio
import contextlib
import json
import socket
import time

import httpx
import uvicorn

from gateway.app import Services, create_app
from gateway.auth import App, StaticKeys, key_hash
from gateway.engine import Call, Engine, Model
from gateway.ledger import Ledger
from gateway.limits import Limits
from gateway.types import ModelRequest, ProviderError

URL = "/v1/chat/completions"
MSG = [{"role": "user", "content": "hi"}]
DOWN = ProviderError("unavailable", True)
MASTER = b"k" * 32
REDIS = "redis://127.0.0.1:9279/0"


def M(name, p, q=0.9, price=1_000_000, **k):
    return Model(name, p, q, price, price, **k)


def new_ledger(tmp_path, amount=10_000_000):
    led = Ledger(str(tmp_path / "l.db"))
    led.fund("1", "t", amount)
    return led


def call(deadline=5.0, max_tokens=50, **k):
    return Call("t", ModelRequest([dict(m) for m in MSG], max_tokens), 0.5,
                deadline=time.monotonic() + deadline, **k)


def clean(led):
    r = led.reconcile()
    assert all(v == 0 for v in r.values()), r
    with led.tx() as db:
        assert db.execute("SELECT count(*) FROM hold WHERE state='open'").fetchone()[0] == 0


def services(ledger, *models, app=None, engine_kw=None, **kw):
    eng = Engine(list(models), ledger, **(engine_kw or {}))
    keys = kw.pop("keys", None) or StaticKeys({key_hash("k"): app or App("t", rate=1e5,
                                                                        burst=1e5, tpm=10**9)})
    return Services(eng, keys, kw.pop("limits", None) or Limits(), **kw)


def client(sv, **kw):
    return httpx.AsyncClient(transport=httpx.ASGITransport(create_app(sv.engine, services=sv)),
                             base_url="http://t", headers={"Authorization": "Bearer k"}, **kw)


def body(text="hi", **k):
    return {"messages": [{"role": "user", "content": text}], **k}


@contextlib.asynccontextmanager
async def serve(app):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    srv = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False,
                                        timeout_graceful_shutdown=2, lifespan="off"))
    t = asyncio.create_task(srv.serve(sockets=[s]))
    while not srv.started:
        await asyncio.sleep(0.005)
    try:
        yield s.getsockname()[1]
    finally:
        srv.should_exit = True
        await t
        s.close()


def raw_request(payload: dict, port: int, extra="") -> bytes:
    b = json.dumps(payload).encode()
    return (f"POST {URL} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer k\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(b)}\r\n{extra}\r\n"
            ).encode() + b


async def until(fn, timeout=5.0):
    end = time.monotonic() + timeout
    while not fn():
        assert time.monotonic() < end, "condition not reached"
        await asyncio.sleep(0.01)
