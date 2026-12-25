import asyncio
import math

from redis.asyncio import Redis

# Tokens may go below zero: each caller books the next free slot and sleeps until it comes up,
# so nobody has to poll. Redis supplies the clock, which keeps every worker on the same time.
TAKE = """
local rate, burst, max_wait = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local time = redis.call('TIME')
local now = tonumber(time[1]) + tonumber(time[2]) / 1000000
local saved = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(saved[1]) or burst
local at = tonumber(saved[2]) or now
tokens = math.min(burst, tokens + math.max(0, now - at) * rate) - 1
local wait = 0
if tokens < 0 then wait = -tokens / rate end
if wait > max_wait then return {0, string.format('%.6f', wait)} end
redis.call('HSET', KEYS[1], 'tokens', string.format('%.6f', tokens),
    'at', string.format('%.6f', now))
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))
return {1, string.format('%.6f', wait)}
"""


class RateLimited(Exception):
    pass


class RateLimiter:
    def __init__(
        self, redis: Redis, per_minute: float, burst: int, max_wait_seconds: float
    ) -> None:
        self.redis = redis
        self.rate = per_minute / 60
        self.burst = burst
        self.max_wait = max_wait_seconds
        self.ttl = math.ceil(burst / self.rate + max_wait_seconds) + 1
        self.take = redis.register_script(TAKE)

    async def reserve(self, tenant_id: str) -> float:
        booked, wait = await self.take(
            keys=[f"agentflow:llm:bucket:{tenant_id}"],
            args=[self.rate, self.burst, self.max_wait, self.ttl],
        )
        if not int(booked):
            raise RateLimited(f"tenant {tenant_id} is over its model limit for {float(wait):.0f}s")
        return float(wait)

    async def wait(self, tenant_id: str) -> None:
        delay = await self.reserve(tenant_id)
        if delay:
            await asyncio.sleep(delay)
