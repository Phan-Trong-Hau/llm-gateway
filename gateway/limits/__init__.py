"""Distributed limits. Each decision is one Lua script using the Redis clock, so concurrent
replicas cannot interleave a read with a write and gateway clock skew does not matter."""

import logging
import time
from contextlib import suppress

import redis.asyncio as aioredis
from redis.exceptions import NoScriptError, RedisError, ResponseError

from gateway.limits.local import SlidingWindow, TokenBucket, TokenQuota

__all__ = ["Limits", "RedisGate", "SlidingWindow", "TokenBucket", "TokenQuota"]
log = logging.getLogger("gateway.limits")

NOW = "local t=redis.call('TIME'); local now=t[1]*1000+math.floor(t[2]/1000)\n"
BUCKET = NOW + """
local rate,burst,cost=tonumber(ARGV[1]),tonumber(ARGV[2]),tonumber(ARGV[3])
local s=redis.call('HMGET',KEYS[1],'l','t')
local level=tonumber(s[1]) or burst
local at=tonumber(s[2]) or now
level=math.min(burst,level+math.max(0,now-at)/1000*rate)
local ok=0
if level>=cost then level=level-cost; ok=1 end
redis.call('HSET',KEYS[1],'l',string.format('%.6f',level),'t',now)
redis.call('PEXPIRE',KEYS[1],math.ceil(burst/rate*1000)+1000)
return ok
"""
WINDOW = NOW + """
local limit,win=tonumber(ARGV[1]),tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE',KEYS[1],'-inf',now-win)
if redis.call('ZCARD',KEYS[1])>=limit then return 0 end
redis.call('ZADD',KEYS[1],now,ARGV[3])
redis.call('PEXPIRE',KEYS[1],win+1000)
return 1
"""
# KEYS: zset rid->time, hash rid->tokens, running sum
RESERVE = NOW + """
local win,tokens,limit=tonumber(ARGV[1]),tonumber(ARGV[2]),tonumber(ARGV[3])
for _,id in ipairs(redis.call('ZRANGEBYSCORE',KEYS[1],'-inf',now-win)) do
  local n=tonumber(redis.call('HGET',KEYS[2],id) or '0')
  redis.call('DECRBY',KEYS[3],n); redis.call('HDEL',KEYS[2],id); redis.call('ZREM',KEYS[1],id)
end
local used=tonumber(redis.call('GET',KEYS[3]) or '0')
if used+tokens>limit then return 0 end
redis.call('ZADD',KEYS[1],now,ARGV[4]); redis.call('HSET',KEYS[2],ARGV[4],tokens)
redis.call('INCRBY',KEYS[3],tokens)
for i=1,3 do redis.call('PEXPIRE',KEYS[i],win+1000) end
return 1
"""
SETTLE = """
local n=redis.call('HGET',KEYS[2],ARGV[1])
if not n then return 0 end
local a=tonumber(ARGV[2])
redis.call('INCRBY',KEYS[3],a-tonumber(n))
if a<=0 then redis.call('HDEL',KEYS[2],ARGV[1]); redis.call('ZREM',KEYS[1],ARGV[1])
else redis.call('HSET',KEYS[2],ARGV[1],a) end
return 1
"""


class RedisGate:
    """Shared Redis connection with a short timeout and its own breaker, so a dead Redis costs
    one slow request per cooldown instead of one per request."""

    def __init__(self, url: str, timeout: float = 0.1, cooldown: float = 2.0):
        # A burst waits for a free connection: running out of them is not an outage.
        self.r = aioredis.Redis(connection_pool=aioredis.BlockingConnectionPool.from_url(
            url, socket_timeout=timeout, socket_connect_timeout=timeout, max_connections=64,
            timeout=2.0, retry=None, protocol=2))
        self.cooldown, self.down_until = cooldown, 0.0
        self.sha: dict[str, str] = {}
        self.failures = 0

    @property
    def up(self) -> bool:
        return time.monotonic() >= self.down_until

    def fail(self, e: Exception) -> None:
        self.failures += 1
        if self.up:
            log.warning("redis unavailable: %s", type(e).__name__)
        self.down_until = time.monotonic() + self.cooldown

    async def call(self, fn):
        """Returns (ok, value). ok False means Redis is down; callers degrade explicitly."""
        if not self.up:
            return False, None
        try:
            return True, await fn(self.r)
        except ResponseError:
            self.failures += 1  # e.g. out of memory: this call degrades, Redis is not down
            return False, None
        except (RedisError, OSError, TimeoutError) as e:
            self.fail(e)
            return False, None

    async def script(self, src: str, keys: list, args: list):
        async def go(r):
            sha = self.sha.get(src)
            if sha is None:
                sha = self.sha[src] = await r.script_load(src)
            try:
                return await r.evalsha(sha, len(keys), *keys, *args)
            except NoScriptError:  # Redis restarted: loads the script again
                return await r.eval(src, len(keys), *keys, *args)
        return await self.call(go)

    async def close(self) -> None:
        with suppress(Exception):
            await self.r.aclose()


class Limits:
    """Redis when up. Otherwise a local limit at `degraded` of the configured value: still
    serving, never unlimited. With N replicas keep degraded <= 1/N."""

    def __init__(self, gate: RedisGate | None = None, degraded: float = 0.25,
                 window: float = 60.0):
        self.gate, self.degraded, self.window = gate, degraded, window
        self.bucket = TokenBucket(1, 1)
        self.quota = TokenQuota(window)
        self.degraded_count = 0

    def _share(self) -> float:
        if self.gate is None:
            return 1.0  # configured single-process mode, not a failure
        self.degraded_count += 1
        return self.degraded

    async def take(self, key: str, rate: float, burst: float) -> bool:
        if self.gate:
            ok, v = await self.gate.script(BUCKET, [f"rl:{{{key}}}"], [rate, burst, 1])
            if ok:
                return v == 1
        s = self._share()
        return self.bucket.take(key, 1, rate * s, max(1, burst * s))

    @staticmethod
    def _keys(key: str) -> list[str]:
        return [f"tq:{{{key}}}:{x}" for x in "zhs"]

    async def reserve_tokens(self, key: str, rid: str, tokens: int, limit: int) -> bool:
        if self.gate:
            ok, v = await self.gate.script(RESERVE, self._keys(key),
                                           [int(self.window * 1000), tokens, limit, rid])
            if ok:
                return v == 1
        return self.quota.reserve(key, rid, tokens, int(limit * self._share()))

    async def settle_tokens(self, key: str, rid: str, actual: int) -> None:
        """Best effort: an unsettled reservation expires with the window anyway."""
        self.quota.settle(key, rid, actual)
        if self.gate:
            await self.gate.script(SETTLE, self._keys(key), [rid, actual])
