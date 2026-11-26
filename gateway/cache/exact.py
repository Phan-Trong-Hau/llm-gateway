"""Exact cache: encrypted, TTL, tenant in the key, in the encryption key and in the AAD."""

import asyncio
import json
from collections.abc import Awaitable, Callable

from gateway.crypto import Box
from gateway.limits import RedisGate

STORE = """
if (redis.call('GET',KEYS[2]) or '0')~=ARGV[3] or (redis.call('GET',KEYS[3]) or '0')~=ARGV[4] then
  return 0 end
redis.call('SET',KEYS[1],ARGV[1],'PX',ARGV[2])
redis.call('SADD',KEYS[4],KEYS[1]); redis.call('PEXPIRE',KEYS[4],ARGV[2]*2)
return 1
"""
ERASE = """
redis.call('INCR',KEYS[1])
local n=0
for _,k in ipairs(redis.call('SMEMBERS',KEYS[2])) do n=n+redis.call('DEL',k) end
redis.call('DEL',KEYS[2])
return n
"""


class ExactCache:
    """Every part that changes the answer is in the key. Redis down means no cache, never an
    error. Epochs make an erase win over an answer still being generated."""

    def __init__(self, gate: RedisGate, box: Box, version: str, ttl: float = 600,
                 max_bytes: int = 256 * 1024):
        self.gate, self.box, self.version, self.ttl, self.max = gate, box, version, ttl, max_bytes

    def key(self, tenant: str, app: str, subject: str, parts: dict) -> str:
        data = json.dumps([self.version, tenant, app, subject, parts], sort_keys=True,
                          ensure_ascii=False, separators=(",", ":")).encode()
        return "c:" + self.box.mac("cache:" + tenant, data)

    def _scope(self, tenant: str, subject: str) -> list[str]:
        t, s = self.box.mac("ct", tenant.encode()), self.box.mac(
            "cs", json.dumps([tenant, subject]).encode())
        return [f"ce:{t}", f"ce:{s}", f"ci:{s}", f"ci:{t}"]

    async def get(self, tenant: str, subject: str, key: str):
        """(value or None, epoch token needed to store, or None when Redis is down)."""
        te, se, _, _ = self._scope(tenant, subject)
        ok, v = await self.gate.call(lambda r: r.mget(key, te, se))
        if not ok:
            return None, None
        epoch = [(x or b"0").decode() for x in v[1:]]
        if v[0] is None:
            return None, epoch
        try:
            return json.loads(self.box.open(tenant, f"{key}:{epoch}", v[0])), epoch
        except Exception:  # noqa: BLE001 - tampered, rotated key or old epoch: treat as a miss
            return None, epoch

    async def put(self, tenant: str, subject: str, key: str, epoch, value: dict) -> bool:
        if epoch is None:
            return False
        data = json.dumps(value, ensure_ascii=False).encode()
        if len(data) > self.max:
            return False
        te, se, si, _ = self._scope(tenant, subject)
        blob = self.box.seal(tenant, f"{key}:{epoch}", data)
        ok, v = await self.gate.script(STORE, [key, te, se, si],
                                       [blob, int(self.ttl * 1000), *epoch])
        return ok and v == 1

    async def erase(self, tenant: str, subject: str | None = None) -> int | None:
        """None = Redis unreachable and the erase did NOT happen; the caller must report it.
        subject None bumps the tenant epoch: every entry becomes unreadable and expires by TTL."""
        te, se, si, ti = self._scope(tenant, subject or "")
        ok, n = await self.gate.script(ERASE, [te, ti] if subject is None else [se, si], [])
        return n if ok else None


class SingleFlight:
    """One producer per key in this process. A follower whose leader fails tries again itself."""

    def __init__(self):
        self.live: dict[str, asyncio.Future] = {}

    def lead(self, key: str) -> Callable[[object], None] | Awaitable:
        f = self.live.get(key)
        if f is not None:
            return asyncio.shield(f)
        f = self.live[key] = asyncio.get_running_loop().create_future()

        def done(value) -> None:
            if self.live.get(key) is f:
                del self.live[key]
            if not f.done():
                f.set_result(value)  # None tells followers to run on their own
        return done
