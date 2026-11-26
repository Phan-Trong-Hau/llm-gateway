"""End to end over real sockets."""

import asyncio
import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import openai
import pytest

from fakeprovider.server import Fakes
from gateway.app import create_app
from gateway.auth import App
from gateway.providers import Delta, Fake, OpenAICompatible
from gateway.providers.base import make_client
from gateway.scheduler import Scheduler
from tests.helpers import (
    URL,
    M,
    body,
    clean,
    client,
    new_ledger,
    raw_request,
    serve,
    services,
    until,
)

TOOL = [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}]


def idle(sv):
    return (not sv.tasks and sv.active == 0 and sv.scheduler.inflight == 0
            and sv.engine.inflight == 0)


async def test_openai_sdk(ledger):
    tc = [{"index": 0, "id": "c1", "type": "function",
           "function": {"name": "f", "arguments": '{"a":1}'}}]
    sv = services(ledger, M("a", Fake("xin ", "chào")))
    async with serve(create_app(sv.engine, services=sv)) as port:
        c = openai.AsyncOpenAI(base_url=f"http://127.0.0.1:{port}/v1", api_key="k", max_retries=0)
        msgs = [{"role": "user", "content": "hi"}]
        r = await c.chat.completions.create(model="auto", messages=msgs)
        assert r.choices[0].message.content == "xin chào" and r.usage.total_tokens > 0
        s = await c.chat.completions.create(model="auto", messages=msgs, stream=True,
                                            stream_options={"include_usage": True})
        chunks = [x async for x in s]
        assert "".join(x.choices[0].delta.content or "" for x in chunks if x.choices) == "xin chào"
        assert chunks[-1].usage.total_tokens > 0
        sv.engine.models[0].provider = Fake(Delta(tool_calls=tc), Delta(finish="tool_calls"))
        r = await c.chat.completions.create(model="auto", messages=msgs, tools=TOOL)
        assert r.choices[0].finish_reason == "tool_calls"
        assert r.choices[0].message.tool_calls[0].function.arguments == '{"a":1}'
        with pytest.raises(openai.BadRequestError):
            await c.chat.completions.create(model="auto", messages=msgs, n=2)
        assert [m.id async for m in await c.models.list()] == ["auto-cheap", "auto", "auto-strong"]
        c.api_key = "bad"
        with pytest.raises(openai.AuthenticationError):
            await c.models.list()
        await c.close()


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("script", [[0.2, "a", 0.2, "b"], ["a", 30.0], [30.0, "a"]])
@pytest.mark.parametrize("delay", [0, 0.02, 0.25])
async def test_disconnect_never_leaks(ledger, stream, script, delay):
    """Before the body is read, before the first chunk, between chunks."""
    p = Fake(*script)
    sv = services(ledger, M("a", p))
    async with serve(create_app(sv.engine, services=sv)) as port:
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(raw_request(body(stream=stream), port))
        await w.drain()
        if delay:
            await asyncio.sleep(delay)
        w.transport.abort()
        await until(lambda: idle(sv), 3)
        assert p.calls == p.closed
        clean(ledger)


async def test_response_object_never_iterated_still_settles(ledger):
    """The regression: the client leaves between our return and the first body chunk."""
    sv = services(ledger, M("a", Fake("a", 30.0, "b")))
    app = create_app(sv.engine, services=sv)
    raw = json.dumps(body(stream=True)).encode()
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await asyncio.sleep(0.05)
        return {"type": "http.disconnect"}

    async def send(m):
        raise OSError("client is gone before response.start")
    with contextlib.suppress(OSError):
        await app(scope_for(app, raw), receive, send)
    await until(lambda: idle(sv))
    clean(ledger)
    assert ledger.balance("spend:t") > 0  # the provider did work; it is not hidden


def scope_for(app, raw, extra=()):
    return {"type": "http", "method": "POST", "path": URL, "raw_path": URL.encode(),
            "query_string": b"", "headers": [(b"authorization", b"Bearer k"), *extra,
                                             (b"content-length", str(len(raw)).encode())],
            "http_version": "1.1", "scheme": "http", "asgi": {"version": "3.0"}, "app": app}


async def test_stuck_client_stops_the_provider_read_and_settles_at_the_deadline(ledger):
    produced = 0

    class Firehose:
        async def stream(self, req):
            nonlocal produced
            for _ in range(300):
                produced += 1
                yield Delta("x" * 500 + " ")
    sv = services(ledger, M("a", Firehose()))
    app = create_app(sv.engine, services=sv)
    raw = json.dumps(body(stream=True, max_tokens=4096)).encode()
    gone, first = asyncio.Event(), [True]

    async def receive():
        if first.pop() if first else False:
            return {"type": "http.request", "body": raw, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(m):
        await asyncio.Event().wait()  # a socket that never drains
    t = asyncio.create_task(app(scope_for(app, raw, [(b"x-request-deadline-ms", b"400")]),
                                receive, send))
    await asyncio.sleep(0.2)
    assert produced <= 70  # 64 queued plus a few in hand: the provider is no longer read
    await until(lambda: not sv.tasks, 3)  # money settled although the socket is still open
    clean(ledger)
    gone.set()
    await t
    assert idle(sv)


async def test_socket_that_never_drains_is_dropped_after_the_grace(ledger, monkeypatch):
    import gateway.app as ga
    monkeypatch.setattr(ga.SSE, "GRACE", 0.1)
    sv = services(ledger, M("a", Fake("x", "y")))
    app = create_app(sv.engine, services=sv)
    raw, first = json.dumps(body(stream=True)).encode(), [True]

    async def receive():
        if first.pop() if first else False:
            return {"type": "http.request", "body": raw, "more_body": False}
        await asyncio.Event().wait()

    async def send(m):
        await asyncio.Event().wait()
    async with asyncio.timeout(3):
        await app(scope_for(app, raw, [(b"x-request-deadline-ms", b"200")]), receive, send)
    assert idle(sv)
    clean(ledger)


async def test_runaway_provider_is_cut(ledger):
    p = Fake(*["x" * 4000] * 4000)  # 16 MB for max_tokens=50
    sv = services(ledger, M("a", p))
    async with client(sv) as c:
        r = await c.post(URL, json=body(stream=True, max_tokens=50))
        assert "stream_interrupted" in r.text and len(r.text) < 200_000
    assert p.closed == 1
    clean(ledger)


async def test_deadline_header_and_data_class(ledger):
    sv = services(ledger, M("a", Fake(5.0, "x")))
    async with client(sv) as c:
        t = time.monotonic()
        r = await c.post(URL, json=body(), headers={"X-Request-Deadline-Ms": "100"})
        assert r.status_code == 504 and time.monotonic() - t < 1
        for h in ({"X-Request-Deadline-Ms": "-1"}, {"X-Request-Deadline-Ms": "1e9"},
                  {"X-Data-Class": "Personal "}, {"X-Data-Class": "secret"}):
            assert (await c.post(URL, json=body(), headers=h)).status_code == 400
    clean(ledger)


async def test_body_limits_and_garbage(ledger):
    sv = services(ledger, M("a", Fake("x")))
    async with client(sv) as c:
        assert (await c.post(URL, content=b"x" * (3 << 20))).status_code == 413

        async def chunked():
            for _ in range(4):
                yield b"x" * (1 << 20)
        assert (await c.post(URL, content=chunked())).status_code == 413
        for b in (b"", b"{", b"[]", b'{"messages":[{"role":"user","content":"SECRET","x":1}]}',
                  b"[" * 100_000, b"\xff\xfe"):
            r = await c.post(URL, content=b)
            assert r.status_code == 400 and "SECRET" not in r.text


async def test_unhandled_error_text_never_reaches_client(ledger):
    sv = services(ledger, M("a", Fake(RuntimeError("sk-provider-secret /path"))))
    async with client(sv) as c:
        r = await c.post(URL, json=body())
        assert r.status_code == 500 and r.json()["error"]["code"] == "internal"
        r = await c.post(URL, json=body(stream=True))
        assert "sk-provider" not in r.text
    clean(ledger)


async def test_token_quota_http(ledger):
    sv = services(ledger, M("a", Fake("x")), app=App("t", tpm=320, rate=1e5, burst=1e5))
    async with client(sv) as c:
        assert (await c.post(URL, json=body(max_tokens=200))).status_code == 200
        await sv.drain()
        assert (await c.post(URL, json=body(max_tokens=200))).status_code == 200  # settled to actual
        r = await c.post(URL, json=body(max_tokens=400))
        assert r.json()["error"]["code"] == "token_quota_exceeded" and "retry-after" in r.headers


async def test_pii_never_reaches_the_provider_and_detector_failure_blocks(ledger):
    p = Fake("gọi lại [PHONE_1] hoặc 0987654321 nhé ok")
    sv = services(ledger, M("a", p))
    text = "sđt 0912345678, mail a@b.vn, MST: 0101234567"
    async with client(sv) as c:
        r = await c.post(URL, json=body(text, tools=[{"type": "function", "function": {
            "name": "f", "description": "gọi 0909123456"}}]))
        out = r.json()["choices"][0]["message"]["content"]
        assert out == "gọi lại [PHONE] hoặc [PHONE] nhé ok"
        seen = json.dumps([p.seen[0].messages, p.seen[0].tools], ensure_ascii=False)
        for x in ("0912345678", "a@b.vn", "0909123456", "0101234567"):
            assert x not in seen

        class Broken:
            def find(self, text):
                raise RuntimeError
        sv.detector = Broken()
        r = await c.post(URL, json=body(text))
        assert r.status_code == 503 and r.json()["error"]["code"] == "pii_unavailable"
        assert p.calls == 1


async def test_pii_restore_only_with_permission(ledger):
    for allowed in (True, False):
        p = Fake("số [PHO", "NE_1", "] và [PHONE_9]")
        sv = services(ledger, M("a", p), app=App("t", pii_restore=allowed, rate=1e5, burst=1e5))
        async with client(sv) as c:
            r = await c.post(URL, json=body("gọi 0912345678"))
            want = "số 0912345678 và [PHONE_9]" if allowed else "số [PHONE] và [PHONE_9]"
            assert r.json()["choices"][0]["message"]["content"] == want


async def test_overload_sheds_with_503_and_recovers(ledger):
    sv = services(ledger, M("a", Fake(0.05, "x")),
                  scheduler=Scheduler(lambda: 2, max_queue=8, per_tenant=4))
    async with client(sv) as c:
        rs = await asyncio.gather(*(c.post(URL, json=body()) for _ in range(40)))
        codes = [r.status_code for r in rs]
        assert codes.count(200) >= 6 and set(codes) == {200, 503}
        assert all("retry-after" in r.headers for r in rs if r.status_code == 503)
        assert (await c.post(URL, json=body())).status_code == 200
    assert idle(sv)
    clean(ledger)


async def test_redis_dies_under_load(ledger, tmp_path):
    """Q2 gate, with a real (throwaway) TCP proxy in front of the compose Redis."""
    import redis as r_

    from gateway.cache import ExactCache
    from gateway.crypto import Box
    from gateway.limits import Limits, RedisGate
    try:
        r_.Redis(port=9279, socket_connect_timeout=.3).ping()
    except r_.RedisError:
        pytest.skip("compose Redis not running")
    writers = []

    async def proxy(r, w):
        writers.append(w)
        try:
            rr, rw = await asyncio.open_connection("127.0.0.1", 9279)
            writers.append(rw)

            async def pipe(a, b):
                while d := await a.read(65536):
                    b.write(d)
                    await b.drain()
            await asyncio.gather(pipe(r, rw), pipe(rr, w))
        except (OSError, RuntimeError):
            pass
    ps = await asyncio.start_server(proxy, "127.0.0.1", 0)
    g = RedisGate(f"redis://127.0.0.1:{ps.sockets[0].getsockname()[1]}/0", timeout=0.2)
    tenant = f"t{os.getpid()}"
    ledger.fund("z", tenant, 10_000_000)
    sv = services(ledger, M("a", Fake(0.01, "x")), limits=Limits(g, degraded=0.1),
                  cache=ExactCache(g, Box(b"k" * 32), "1"),
                  app=App(tenant, rate=0.001, burst=200, cache=True, tpm=10**7))
    async with client(sv) as c:
        rs = [await c.post(URL, json=body()) for _ in range(5)]
        assert all(r.status_code == 200 for r in rs) and sv.limits.degraded_count == 0
        ps.close()
        for w in writers:
            w.transport.abort()
        t = time.monotonic()
        rs = await asyncio.gather(*(c.post(URL, json=body(temperature=0)) for _ in range(100)))
        codes = [r.status_code for r in rs]
        assert codes.count(200) == 20 and codes.count(429) == 80  # degraded: 10% of burst
        assert time.monotonic() - t < 3
        assert await sv.cache.erase(tenant) is None
    await g.close()
    clean(ledger)


SERVER = """
import os, sys
sys.path.insert(0, {root!r})
import pathlib, uvicorn
from gateway.server.build import Settings, build
from gateway.providers import OpenAICompatible
from gateway.providers.base import make_client
from tests.helpers import M
m = M("a", OpenAICompatible("http://127.0.0.1:{fp}/v1", "m", "", make_client(True)))
app = build(Settings(pathlib.Path("/nonexistent"), pathlib.Path({db!r}), b"k"*32), [m])
uvicorn.run(app, host="127.0.0.1", port={port}, log_level="critical", timeout_graceful_shutdown=2)
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("how", ["drain", "force", "kill"])
async def test_sigterm_and_sigkill_mid_stream(tmp_path, how):
    from gateway.auth import KeyStore
    from gateway.ledger import Ledger
    from gateway.pricing import PriceBook
    led = new_ledger(tmp_path)
    ks = KeyStore(led.db)
    ks.add_tenant("t")
    ks.add_app("a", "t")
    key = ks.issue("a")[1]
    PriceBook(led.db).add("a", 1_000_000, 1_000_000, 1_000_000, time.time() - 10, "x")
    path = led.path
    led.db.close()
    n = 12 if how == "drain" else 400
    port = free_port()
    async with serve(Fakes(f"n={n};itl=50")) as fp:
        p = subprocess.Popen([sys.executable, "-c", SERVER.format(
            root=os.getcwd(), fp=fp, db=path, port=port)], stderr=subprocess.PIPE)
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                for _ in range(200):
                    try:
                        if (await c.get(f"http://127.0.0.1:{port}/ready")).status_code == 200:
                            break
                    except httpx.HTTPError:
                        await asyncio.sleep(0.05)
                text = ""
                try:
                    async with c.stream("POST", f"http://127.0.0.1:{port}{URL}",
                                        json=body(stream=True),
                                        headers={"Authorization": f"Bearer {key}"}) as r:
                        assert r.status_code == 200
                        first = True
                        async for line in r.aiter_lines():
                            text += line
                            if first and "content" in line and len(text) > 600:
                                first = False
                                p.send_signal(signal.SIGKILL if how == "kill" else signal.SIGTERM)
                except httpx.HTTPError:
                    pass
            for _ in range(200):
                if p.poll() is not None:
                    break
                await asyncio.sleep(0.05)
            assert p.poll() is not None
        finally:
            p.kill()
    assert ("[DONE]" in text) == (how == "drain")
    led = Ledger(path)
    with led.tx() as db:
        open_ = db.execute("SELECT count(*) FROM hold WHERE state='open'").fetchone()[0]
    assert open_ == (1 if how == "kill" else 0)
    assert led.sweep(time.time() + 1000) == open_
    clean(led)
    assert led.balance("spend:t") > 0
    led.db.close()


async def test_bad_usage_and_hang_over_the_wire(ledger):
    async with serve(Fakes()) as fp:
        cl = make_client(True)

        def model(name, spec, price, **k):
            return M(name, OpenAICompatible(f"http://127.0.0.1:{fp}/v1", f"fake:{spec}", "", cl),
                     price=price, **k)
        sv = services(ledger, model("hang", "hang=1", 1_000_000, ttft_timeout=0.1),
                      model("ok", "n=5;badusage=1;bytes=1", 2_000_000))
        async with client(sv) as c:
            r = await c.post(URL, json=body())
            assert r.status_code == 200 and r.json()["model"] == "ok"
            assert r.json()["usage"]["prompt_tokens"] < 10_000
        await cl.aclose()
    clean(ledger)


async def test_many_disconnects_smoke(ledger):
    """The 10,000 run is bench/disconnects.py."""
    from bench.disconnects import hammer
    r = await hammer(ledger, 200, 20, seed=1)
    assert r["tasks_after"] <= r["tasks_before"] and r["fds_after"] <= r["fds_before"] + 40
    assert r["pool_connections"] <= 1 + 64 and r["orphans"] == 0
    assert r["open_holds"] == 0 and r["active"] == 0


async def test_deny_output_blocks_a_canary_secret(ledger):
    sv = services(ledger, M("a", Fake("mã ZK-77", "31-QX ok")),
                  app=App("t", rate=1e5, burst=1e5, deny_output=["ZK-7731-QX"]))
    async with client(sv) as c:
        r = await c.post(URL, json=body("x", stream=True))
        assert "7731" not in r.text and "[REDACTED]" in r.text
