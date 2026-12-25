import asyncio

import pytest
from redis.asyncio import Redis

from agents.llm.limits import RateLimited, RateLimiter


async def test_burst_is_free_then_callers_queue_up(redis: Redis) -> None:
    limiter = RateLimiter(redis, per_minute=60, burst=3, max_wait_seconds=60)
    waits = sorted(await asyncio.gather(*(limiter.reserve("t1") for _ in range(6))))
    assert waits[:3] == [0, 0, 0]
    assert waits[3:] == pytest.approx([1, 2, 3], abs=0.5)


async def test_tenants_do_not_share_a_bucket(redis: Redis) -> None:
    limiter = RateLimiter(redis, per_minute=1, burst=1, max_wait_seconds=0)
    assert await limiter.reserve("busy") == 0
    with pytest.raises(RateLimited):
        await limiter.reserve("busy")
    assert await limiter.reserve("quiet") == 0


async def test_refused_callers_do_not_push_the_queue_back(redis: Redis) -> None:
    limiter = RateLimiter(redis, per_minute=60, burst=1, max_wait_seconds=1.5)
    await limiter.reserve("t1")
    await limiter.reserve("t1")
    for _ in range(5):
        with pytest.raises(RateLimited):
            await limiter.reserve("t1")
    await asyncio.sleep(1.1)
    assert await limiter.reserve("t1") <= 1.5


async def test_bucket_refills_and_expires(redis: Redis) -> None:
    limiter = RateLimiter(redis, per_minute=600, burst=1, max_wait_seconds=1)
    await limiter.reserve("t1")
    await asyncio.sleep(0.2)
    assert await limiter.reserve("t1") == 0
    assert 0 < await redis.ttl("agentflow:llm:bucket:t1") <= 5
