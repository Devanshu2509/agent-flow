import asyncio
import uuid
from datetime import timedelta

import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from engine.connections import SessionFactory
from engine.db import OutboxMessage
from engine.outbox import enqueue, publish_pending
from engine.relay import run_relay
from tests.integration.helpers import stream_fields, stream_payloads

UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"


async def unpublished(session: AsyncSession) -> list[int]:
    rows = await session.scalars(
        select(OutboxMessage.id).where(OutboxMessage.published_at.is_(None))
    )
    return list(rows)


async def test_pending_messages_are_published_in_order(session: AsyncSession, redis: Redis) -> None:
    enqueue(session, "agentflow:steps", {"run_id": "r1"})
    enqueue(session, "agentflow:steps", {"run_id": "r2"})
    enqueue(session, "agentflow:other", {"run_id": "r3"})
    await session.flush()

    published = await publish_pending(session, redis)

    assert published == 3
    assert await stream_payloads(redis, "agentflow:steps") == [{"run_id": "r1"}, {"run_id": "r2"}]
    assert await stream_payloads(redis, "agentflow:other") == [{"run_id": "r3"}]
    assert await unpublished(session) == []


async def test_stream_entries_carry_the_outbox_id(session: AsyncSession, redis: Redis) -> None:
    enqueue(session, "agentflow:steps", {"run_id": "r1"})
    await session.flush()
    row_id = (await unpublished(session))[0]

    await publish_pending(session, redis)

    [fields] = await stream_fields(redis, "agentflow:steps")
    assert fields["outbox_id"] == str(row_id)


async def test_published_messages_are_not_sent_again(session: AsyncSession, redis: Redis) -> None:
    enqueue(session, "agentflow:steps", {"run_id": "r1"})
    await session.flush()

    assert await publish_pending(session, redis) == 1
    assert await publish_pending(session, redis) == 0
    assert await redis.xlen("agentflow:steps") == 1


async def test_batch_size_is_respected(session: AsyncSession, redis: Redis) -> None:
    for number in range(5):
        enqueue(session, "agentflow:steps", {"n": number})
    await session.flush()

    assert await publish_pending(session, redis, limit=2) == 2
    assert await publish_pending(session, redis, limit=2) == 2
    assert await publish_pending(session, redis, limit=2) == 1
    assert [p["n"] for p in await stream_payloads(redis, "agentflow:steps")] == [0, 1, 2, 3, 4]


async def test_rows_stay_unpublished_when_redis_is_down(session: AsyncSession) -> None:
    enqueue(session, "agentflow:steps", {"run_id": "r1"})
    await session.flush()
    broken = Redis.from_url(UNREACHABLE_REDIS, decode_responses=True)

    with pytest.raises(RedisConnectionError):
        await publish_pending(session, broken)

    assert len(await unpublished(session)) == 1
    await broken.aclose()


async def test_rows_locked_by_one_relay_are_skipped_by_another(
    db_engine: AsyncEngine, sessions: SessionFactory, redis: Redis
) -> None:
    stream = f"agentflow:test-{uuid.uuid4()}"
    async with sessions() as setup, setup.begin():
        enqueue(setup, stream, {"run_id": "r1"})

    async with sessions() as first, first.begin():
        locked = await first.execute(
            select(OutboxMessage.id)
            .where(OutboxMessage.published_at.is_(None))
            .with_for_update(skip_locked=True)
        )
        assert len(locked.all()) == 1

        async with sessions() as second, second.begin():
            assert await publish_pending(second, redis) == 0

    async with sessions() as cleanup, cleanup.begin():
        assert await publish_pending(cleanup, redis) == 1
    assert await redis.xlen(stream) == 1


async def test_relay_publishes_committed_messages_until_stopped(
    sessions: SessionFactory, redis: Redis
) -> None:
    stream = f"agentflow:test-{uuid.uuid4()}"
    stop = asyncio.Event()
    relay = asyncio.create_task(run_relay(sessions, redis, stop, idle_seconds=0.05))

    async with sessions() as session, session.begin():
        for number in range(3):
            enqueue(session, stream, {"n": number})

    async with asyncio.timeout(5):
        while await redis.xlen(stream) < 3:  # noqa: ASYNC110 - polling another process's output
            await asyncio.sleep(0.05)

    stop.set()
    await asyncio.wait_for(relay, 2)
    assert [p["n"] for p in await stream_payloads(redis, stream)] == [0, 1, 2]


async def test_relay_keeps_running_while_redis_is_down(
    sessions: SessionFactory, redis: Redis
) -> None:
    stream = f"agentflow:test-{uuid.uuid4()}"
    async with sessions() as session, session.begin():
        enqueue(session, stream, {"run_id": "r1"})

    broken = Redis.from_url(UNREACHABLE_REDIS, decode_responses=True)
    stop = asyncio.Event()
    relay = asyncio.create_task(
        run_relay(sessions, broken, stop, idle_seconds=0.05, max_backoff_seconds=0.1)
    )
    await asyncio.sleep(0.5)

    assert not relay.done()
    stop.set()
    await asyncio.wait_for(relay, 2)
    await broken.aclose()

    async with sessions() as recovery, recovery.begin():
        assert await publish_pending(recovery, redis) == 1
    assert await stream_payloads(redis, stream) == [{"run_id": "r1"}]


async def test_delayed_messages_wait_until_due(session: AsyncSession, redis: Redis) -> None:
    enqueue(session, "agentflow:later", {"n": 1}, delay=timedelta(hours=1))
    enqueue(session, "agentflow:later", {"n": 2})
    await session.flush()

    assert await publish_pending(session, redis) == 1
    assert await stream_payloads(redis, "agentflow:later") == [{"n": 2}]
