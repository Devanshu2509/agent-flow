import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from engine.connections import SessionFactory
from engine.db import OutboxMessage, Run
from engine.events import EventType
from engine.outbox import STEPS_STREAM
from engine.reaper import requeue_stuck_runs, run_reaper
from engine.runs import start_run
from engine.worker import Worker, WorkerConfig
from engine.workflow import StepContext, StepResult
from tests.integration.factories import create_run
from tests.integration.helpers import (
    history,
    new_run,
    relaying,
    run_row,
    running,
    status_is,
    steps,
    wait_until,
)

STUCK_AFTER = timedelta(minutes=5)


def short_lease(claim_idle_ms: int = 60_000) -> WorkerConfig:
    return WorkerConfig(
        lease=timedelta(seconds=1),
        heartbeat_seconds=0.3,
        block_ms=50,
        claim_idle_ms=claim_idle_ms,
        claim_every_seconds=0.1,
    )


@asynccontextmanager
async def reaping(sessions: SessionFactory) -> AsyncIterator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(run_reaper(sessions, stop, interval_seconds=0.2))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)


class CrashOnFirstCall:
    def __init__(self, run_id: uuid.UUID) -> None:
        self.run_id = run_id
        self.calls = 0
        self.started = asyncio.Event()

    async def __call__(self, ctx: StepContext) -> StepResult:
        if ctx.run_id != self.run_id:
            return StepResult()
        self.calls += 1
        if self.calls == 1:
            self.started.set()
            await asyncio.Event().wait()
        return StepResult(output={"calls": self.calls})


async def crash_mid_step(sessions: SessionFactory, redis: Redis, step: CrashOnFirstCall) -> None:
    doomed = Worker(sessions, redis, steps(step), name="doomed", config=short_lease())
    task = asyncio.create_task(doomed.run(asyncio.Event()))
    await asyncio.wait_for(step.started.wait(), 5)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_unacked_message_is_claimed_after_worker_dies(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await new_run(sessions)
    step = CrashOnFirstCall(run_id)

    async with relaying(sessions, redis):
        await crash_mid_step(sessions, redis, step)
        survivor = Worker(sessions, redis, steps(step), config=short_lease(claim_idle_ms=1500))
        async with running(survivor):
            await wait_until(status_is(sessions, run_id, "completed"))

    assert step.calls == 2
    assert (await history(sessions, run_id)).count(EventType.STEP_STARTED) == 2
    assert (await history(sessions, run_id)).count(EventType.STEP_COMPLETED) == 1


async def test_reaper_requeues_run_whose_lease_expired(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await new_run(sessions)
    step = CrashOnFirstCall(run_id)

    async with relaying(sessions, redis):
        await crash_mid_step(sessions, redis, step)
        await redis.delete(STEPS_STREAM)
        survivor = Worker(sessions, redis, steps(step), config=short_lease())
        async with reaping(sessions), running(survivor):
            await wait_until(status_is(sessions, run_id, "completed"))

    assert step.calls == 2
    assert (await run_row(sessions, run_id)).output == {"calls": 2}


async def stuck_run(
    session: AsyncSession,
    *,
    lease_owner: str | None = None,
    lease_offset: timedelta | None = None,
    idle_for: timedelta = timedelta(0),
    published: bool = True,
) -> uuid.UUID:
    run = await create_run(session)
    await start_run(session, run.id, {}, "a")
    await session.flush()
    if published:
        await session.execute(
            update(OutboxMessage)
            .where(OutboxMessage.payload["run_id"].astext == str(run.id))
            .values(published_at=func.now())
        )
    expires = func.now() + lease_offset if lease_offset is not None else None
    await session.execute(
        update(Run)
        .where(Run.id == run.id)
        .values(
            lease_owner=lease_owner,
            lease_expires_at=expires,
            updated_at=func.now() - idle_for,
        )
    )
    return run.id


async def requeued_messages(session: AsyncSession, run_id: uuid.UUID) -> list[object]:
    result = await session.scalars(
        select(OutboxMessage.payload).where(
            OutboxMessage.payload["run_id"].astext == str(run_id),
            OutboxMessage.published_at.is_(None),
        )
    )
    return list(result.all())


async def test_reaper_picks_only_stuck_runs(session: AsyncSession) -> None:
    expired = await stuck_run(session, lease_owner="dead", lease_offset=timedelta(seconds=-1))
    live = await stuck_run(session, lease_owner="alive", lease_offset=timedelta(seconds=30))
    lost = await stuck_run(session, idle_for=timedelta(minutes=10))
    queued = await stuck_run(session, idle_for=timedelta(minutes=10), published=False)
    fresh = await stuck_run(session)

    requeued = await requeue_stuck_runs(session, STUCK_AFTER, limit=1000)

    assert expired in requeued
    assert lost in requeued
    assert {live, queued, fresh}.isdisjoint(requeued)


async def test_reaper_clears_lease_and_requeues_current_attempt(session: AsyncSession) -> None:
    run_id = await stuck_run(session, lease_owner="dead", lease_offset=timedelta(seconds=-1))

    await requeue_stuck_runs(session, STUCK_AFTER, limit=1000)

    run = await session.get(Run, run_id, populate_existing=True)
    assert run is not None
    assert run.lease_owner is None
    assert await requeued_messages(session, run_id) == [
        {"run_id": str(run_id), "step_id": "a", "attempt": 1}
    ]


async def test_reaper_ignores_finished_runs(session: AsyncSession) -> None:
    run_id = await stuck_run(session, lease_owner="dead", lease_offset=timedelta(seconds=-1))
    await session.execute(update(Run).where(Run.id == run_id).values(status="completed"))

    assert run_id not in await requeue_stuck_runs(session, STUCK_AFTER, limit=1000)
