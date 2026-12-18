import asyncio
import json
import uuid
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import func, select, update

from engine.connections import SessionFactory
from engine.db import Run
from engine.events import EventType
from engine.outbox import STEPS_STREAM
from engine.retries import RetryPolicy
from engine.state import RunState
from engine.worker import StepResult, Worker, WorkerConfig, ensure_group
from tests.integration.helpers import (
    FAST,
    history,
    new_run,
    pending_count,
    publish,
    run_row,
    running,
    status_is,
    wait_until,
)


async def two_steps(state: RunState, step_id: str) -> StepResult:
    if step_id == "a":
        return StepResult(output={"seen": state.input["ticket"]}, next_step="b")
    return StepResult(output={"done": True})


async def test_runs_steps_until_complete(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)
    worker = Worker(sessions, redis, two_steps, config=FAST)

    async with running(worker):
        await publish(sessions, redis)
        await wait_until(lambda: publish_and_check(sessions, redis, run_id, "completed"))

    assert await history(sessions, run_id) == [
        EventType.RUN_CREATED,
        EventType.STEP_SCHEDULED,
        EventType.STEP_STARTED,
        EventType.STEP_COMPLETED,
        EventType.STEP_SCHEDULED,
        EventType.STEP_STARTED,
        EventType.STEP_COMPLETED,
        EventType.RUN_COMPLETED,
    ]
    run = await run_row(sessions, run_id)
    assert run.output == {"done": True}
    assert run.lease_owner is None
    assert await pending_count(redis) == 0


async def publish_and_check(
    sessions: SessionFactory, redis: Redis, run_id: uuid.UUID, status: str
) -> bool:
    await publish(sessions, redis)
    return await status_is(sessions, run_id, status)()


async def test_duplicate_messages_run_the_step_once(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)
    calls: list[str] = []

    async def counting(state: RunState, step_id: str) -> StepResult:
        calls.append(step_id)
        return StepResult()

    message = {"payload": json.dumps({"run_id": str(run_id), "step_id": "a"})}
    await ensure_group(redis)
    for _ in range(3):
        await redis.xadd(STEPS_STREAM, message)  # type: ignore[arg-type]

    async with running(Worker(sessions, redis, counting, config=FAST)):
        await wait_until(status_is(sessions, run_id, "completed"))
        await wait_until(lambda: pending_is_zero(redis))

    assert calls == ["a"]
    assert (await history(sessions, run_id)).count(EventType.STEP_COMPLETED) == 1


async def pending_is_zero(redis: Redis) -> bool:
    return await pending_count(redis) == 0


async def test_skips_runs_leased_by_someone_else(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(lease_owner="other", lease_expires_at=func.now() + timedelta(minutes=5))
        )

    async with running(Worker(sessions, redis, two_steps, config=FAST)):
        await publish(sessions, redis)
        await wait_until(lambda: pending_is_zero(redis))

    assert await history(sessions, run_id) == [EventType.RUN_CREATED, EventType.STEP_SCHEDULED]
    assert (await run_row(sessions, run_id)).lease_owner == "other"


async def test_failing_step_fails_the_run(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)

    async def broken(state: RunState, step_id: str) -> StepResult:
        raise RuntimeError("model said no")

    config = WorkerConfig(heartbeat_seconds=0.1, block_ms=50, retry=RetryPolicy(max_attempts=1))
    async with running(Worker(sessions, redis, broken, config=config)):
        await publish(sessions, redis)
        await wait_until(status_is(sessions, run_id, "failed"))

    assert (await history(sessions, run_id))[-2:] == [EventType.STEP_FAILED, EventType.RUN_FAILED]
    assert (await run_row(sessions, run_id)).lease_owner is None


async def test_heartbeat_keeps_lease_during_slow_step(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await new_run(sessions)
    config = WorkerConfig(lease=timedelta(seconds=1), heartbeat_seconds=0.2, block_ms=50)
    started = asyncio.Event()

    async def slow(state: RunState, step_id: str) -> StepResult:
        started.set()
        await asyncio.sleep(2.5)
        return StepResult()

    async with running(Worker(sessions, redis, slow, config=config)):
        await publish(sessions, redis)
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.sleep(1.5)
        async with sessions() as session:
            expires = await session.scalar(
                select(Run.lease_expires_at > func.now()).where(Run.id == run_id)
            )
        assert expires, "lease should still be live after outliving its ttl"
        await wait_until(status_is(sessions, run_id, "completed"))


async def test_lost_lease_stops_the_step_and_writes_nothing(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await new_run(sessions)
    started = asyncio.Event()
    finished = asyncio.Event()

    async def slow(state: RunState, step_id: str) -> StepResult:
        started.set()
        await asyncio.sleep(5)
        finished.set()
        return StepResult()

    async with running(Worker(sessions, redis, slow, config=FAST)):
        await publish(sessions, redis)
        await asyncio.wait_for(started.wait(), 5)
        async with sessions() as session, session.begin():
            await session.execute(update(Run).where(Run.id == run_id).values(lease_owner="thief"))
        await asyncio.sleep(0.5)

    assert not finished.is_set()
    assert EventType.STEP_COMPLETED not in await history(sessions, run_id)
    assert await pending_count(redis) == 1
