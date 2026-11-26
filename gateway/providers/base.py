import asyncio
import email.utils
import ipaddress
import json
import socket
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Protocol
from urllib.parse import urlsplit

import httpcore
import httpx

from gateway.types import Delta, ModelRequest, ProviderError


class Provider(Protocol):
    def stream(self, req: ModelRequest) -> AsyncIterator[Delta]: ...


class Fake:
    """Scripted provider. script items: text, Delta, Exception, or float (delay seconds)."""

    def __init__(self, *script):
        self.script, self.calls, self.closed, self.seen = script, 0, 0, []

    async def stream(self, req):
        self.calls += 1
        self.seen.append(req)
        try:
            for s in self.script:
                if isinstance(s, Exception):
                    raise s
                if isinstance(s, float):
                    await asyncio.sleep(s)
                else:
                    yield Delta(s) if isinstance(s, str) else s
        finally:
            self.closed += 1


class BlockedAddress(Exception):
    pass


class GuardedBackend(httpcore.AsyncNetworkBackend):
    """Resolve, check every address, then dial the checked IP (no second DNS lookup to rebind).

    Only operator-configured URLs reach this; it limits the damage of a bad or hijacked name."""

    def __init__(self, allow_private: bool):
        self.allow_private, self.inner = allow_private, httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None,
                          socket_options=None):
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as e:
            raise httpcore.ConnectError("dns") from e
        for info in infos:
            check_ip(info[4][0], self.allow_private)
        return await self.inner.connect_tcp(infos[0][4][0], port, timeout, local_address,
                                            socket_options)


def check_ip(raw: str, allow_private: bool) -> None:
    ip = ipaddress.ip_address(raw.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise BlockedAddress(raw)  # cloud metadata lives on link-local
    if not allow_private and not ip.is_global:
        raise BlockedAddress(raw)
    if allow_private and ip.is_global:
        raise BlockedAddress(raw)  # a "local" provider must not resolve to the internet


def check_url(url: str, allow_private: bool) -> str:
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password \
            or p.query or p.fragment:
        raise ValueError("bad provider url")
    if p.scheme == "http" and not allow_private:
        raise ValueError("public providers need https")
    try:
        check_ip(p.hostname, allow_private)
    except BlockedAddress:
        raise ValueError("blocked provider address") from None
    except ValueError:
        pass  # a name: checked at connect time
    return url.rstrip("/")


def make_client(allow_private: bool = False, max_connections: int = 256,
                connect: float = 5.0) -> httpx.AsyncClient:
    tr = httpx.AsyncHTTPTransport(
        limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=64,
                            keepalive_expiry=30), retries=0)
    tr._pool._network_backend = GuardedBackend(allow_private)
    # read timeouts are owned by the engine (time to first token, idle gap, total)
    return httpx.AsyncClient(
        transport=tr, follow_redirects=False, trust_env=False,
        headers={"Accept-Encoding": "identity", "User-Agent": "llm-gateway"},
        timeout=httpx.Timeout(None, connect=connect, pool=connect, write=30))


def retry_after(headers: httpx.Headers) -> float | None:
    v = headers.get("retry-after")
    if not v:
        return None
    try:
        s = float(v)
    except ValueError:
        try:
            s = email.utils.parsedate_to_datetime(v).timestamp() - time.time()
        except (ValueError, TypeError):
            return None
    return s if 0 <= s < 86_400 else None


def http_error(r: httpx.Response) -> ProviderError:
    """The body is never read into the error: it may echo keys or prompts."""
    s = r.status_code
    if s == 429:
        return ProviderError("rate_limited", True, retry_after(r.headers))
    if s in (500, 502, 503, 504, 529):
        return ProviderError("unavailable", True, retry_after(r.headers))
    if s in (408,):
        return ProviderError("timeout", True)
    if s in (401, 403):
        return ProviderError("auth", True)  # our key is bad, not the client's request
    if 300 <= s < 400:
        return ProviderError("redirect_blocked", True)
    if s >= 500:
        return ProviderError("unavailable", True)
    return ProviderError("rejected", False)


_reaping: set[asyncio.Task] = set()


def reap_orphans(client: httpx.AsyncClient) -> None:
    """httpcore 1.0 keeps a connection in its pool forever when the request is cancelled after
    the connection was assigned but before it was used (state NEW: not idle, not closed, owned
    by nobody). Enough client disconnects then exhaust the pool. Found by bench/disconnects.py;
    uses private attributes, so httpcore is pinned and tests/test_server.py covers it."""
    pool = getattr(getattr(client, "_transport", None), "_pool", None)
    if pool is None:
        return  # a mock transport
    owned = {id(r.connection) for r in pool._requests if r.connection is not None}
    orphans = [c for c in pool._connections
               if id(c) not in owned and not c.is_idle() and not c.is_closed()]
    for c in orphans:
        pool._connections.remove(c)

    async def close():
        for c in [*orphans, *pool._assign_requests_to_connections()]:
            await c.aclose()
    if orphans:
        detach(close())


def detach(coro) -> asyncio.Task:
    t = asyncio.create_task(coro)
    _reaping.add(t)
    t.add_done_callback(_reaping.discard)
    return t


class open_stream:
    """POST and yield the response; maps transport errors to ProviderError."""

    def __init__(self, client: httpx.AsyncClient, url: str, body: dict, headers: dict):
        self.client = client
        self.ctx = client.stream("POST", url, json=body, headers=headers)

    async def __aenter__(self) -> httpx.Response:
        try:
            r = self.response = await self.ctx.__aenter__()
        except BaseException:
            reap_orphans(self.client)
            raise
        if r.status_code != 200:
            e = http_error(r)
            await self.__aexit__()
            raise e
        return r

    async def __aexit__(self, *exc):
        # httpcore shields its close with anyio, which a plain task.cancel() goes through.
        # Closing in its own task cannot be interrupted.
        await asyncio.shield(detach(self._close()))

    async def _close(self):
        with suppress(httpx.HTTPError, OSError):
            await self.ctx.__aexit__(None, None, None)
        # Reading to the end also closes, inside the cancellable reader: if that was cut short,
        # the response says "closed" while the pool still counts the request. Force it out.
        ps = getattr(getattr(self.response.stream, "_stream", None), "_httpcore_stream", None)
        pool, req = getattr(ps, "_pool", None), getattr(ps, "_pool_request", None)
        if pool is not None and req in pool._requests:
            pool._requests.remove(req)
            reap_orphans(self.client)


async def finish_reading(chunks, limit: float = 0.05) -> None:
    """Read to the end of the body so the connection can be reused; give up quickly."""
    with suppress(TimeoutError, httpx.HTTPError):
        async with asyncio.timeout(limit):
            async for _ in chunks:
                pass


def normalise(e: Exception) -> ProviderError:
    if isinstance(e, ProviderError):
        return e
    if isinstance(e, BlockedAddress):
        return ProviderError("blocked_address", True)
    if isinstance(e, httpx.TimeoutException):
        return ProviderError("timeout", True)
    if isinstance(e, (httpx.HTTPError, httpcore.NetworkError, OSError)):
        return ProviderError("transport", True)
    return ProviderError("bad_payload", True)


def loads(s: str) -> dict:
    d = json.loads(s)
    if not isinstance(d, dict):
        raise ValueError("not an object")  # noqa: TRY004
    return d


def nonneg(x) -> int:
    if type(x) is not int or x < 0:
        raise ValueError("bad token count")
    return x
