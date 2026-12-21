import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import cast

from redis.asyncio import Redis

from engine import events
from engine.connections import SessionFactory
from engine.db import Run
from engine.outbox import STEPS_STREAM, publish_pending
from engine.relay import run_relay
from engine.runs import start_run
from engine.worker import GROUP, Worker, WorkerConfig
from engine.workflow import Step, StepFn
from tests.integration.factories import create_run

FAST = WorkerConfig(lease=timedelta(seconds=30), heartbeat_seconds=0.1, block_ms=50)


async def new_run(sessions: SessionFactory, first_step: str = "a") -> uuid.UUID:
    async with sessions() as session, session.begin():
        run = await create_run(session)
        run_id = run.id
        await start_run(session, run_id, {"ticket": 1}, first_step)
    return run_id


async def publish(sessions: SessionFactory, redis: Redis) -> None:
    async with sessions() as session, session.begin():
        await publish_pending(session, redis, limit=1000)


async def history(sessions: SessionFactory, run_id: uuid.UUID) -> list[str]:
    async with sessions() as session:
        return [event.type for event in await events.load(session, run_id)]


async def run_row(sessions: SessionFactory, run_id: uuid.UUID) -> Run:
    async with sessions() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        return run


async def pending_count(redis: Redis) -> int:
    summary = await redis.xpending(STEPS_STREAM, GROUP)
    return int(summary["pending"])


async def wait_until(check: Callable[[], Awaitable[bool]], seconds: float = 10.0) -> None:
    async with asyncio.timeout(seconds):
        while not await check():  # noqa: ASYNC110
            await asyncio.sleep(0.05)


@asynccontextmanager
async def running(worker: Worker) -> AsyncIterator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)


def status_is(
    sessions: SessionFactory, run_id: uuid.UUID, status: str
) -> Callable[[], Awaitable[bool]]:
    async def check() -> bool:
        return (await run_row(sessions, run_id)).status == status

    return check


@asynccontextmanager
async def relaying(sessions: SessionFactory, redis: Redis) -> AsyncIterator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(run_relay(sessions, redis, stop, idle_seconds=0.05))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)


async def stream_fields(redis: Redis, stream: str) -> list[dict[str, str]]:
    entries = cast(list[tuple[str, dict[str, str]]], await redis.xrange(stream))
    return [fields for _, fields in entries]


async def stream_payloads(redis: Redis, stream: str) -> list[dict[str, object]]:
    return [json.loads(fields["payload"]) for fields in await stream_fields(redis, stream)]


class EveryStep:
    def __init__(self, fn: StepFn) -> None:
        self.fn = fn

    def step(self, workflow: str | None, step_id: str) -> Step:
        return Step(self.fn)


def steps(fn: StepFn) -> EveryStep:
    return EveryStep(fn)
