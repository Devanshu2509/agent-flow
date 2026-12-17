import asyncio
import contextlib
import json
import logging
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from engine import events, leases
from engine.connections import SessionFactory
from engine.db import Run
from engine.events import ConcurrencyError, EventType, Json, NewEvent, RecordedEvent
from engine.leases import LeaseLost
from engine.outbox import STEPS_STREAM
from engine.relay import wait_or_stop
from engine.runs import schedule_step
from engine.state import RunState, replay

log = logging.getLogger(__name__)

GROUP = "workers"


@dataclass(frozen=True)
class StepResult:
    output: Json = field(default_factory=dict)
    next_step: str | None = None


StepRunner = Callable[[RunState, str], Awaitable[StepResult]]


@dataclass(frozen=True)
class WorkerConfig:
    lease: timedelta = timedelta(seconds=30)
    heartbeat_seconds: float = 10.0
    block_ms: int = 1000
    max_backoff_seconds: float = 5.0


@dataclass(frozen=True)
class StepMessage:
    message_id: str
    run_id: uuid.UUID
    step_id: str


def worker_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


async def ensure_group(redis: Redis, stream: str = STEPS_STREAM) -> None:
    try:
        await redis.xgroup_create(stream, GROUP, id="0", mkstream=True)
    except ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise


class Worker:
    def __init__(
        self,
        sessions: SessionFactory,
        redis: Redis,
        runner: StepRunner,
        *,
        name: str | None = None,
        config: WorkerConfig | None = None,
        stream: str = STEPS_STREAM,
    ) -> None:
        self.sessions = sessions
        self.redis = redis
        self.runner = runner
        self.name = name or worker_name()
        self.config = config or WorkerConfig()
        self.stream = stream

    async def run(self, stop: asyncio.Event) -> None:
        await ensure_group(self.redis, self.stream)
        failures = 0
        while not stop.is_set():
            try:
                message = await self.read()
                if message:
                    await self.handle(message)
            except Exception:
                failures += 1
                delay = min(self.config.max_backoff_seconds, 0.1 * 2**failures)
                log.exception("worker %s failed, retrying in %.1fs", self.name, delay)
                await wait_or_stop(stop, delay)
                continue
            failures = 0

    async def read(self) -> StepMessage | None:
        response = await self.redis.xreadgroup(
            GROUP, self.name, {self.stream: ">"}, count=1, block=self.config.block_ms
        )
        entries = cast(list[tuple[str, list[tuple[str, dict[str, str]]]]], response or [])
        for _, messages in entries:
            for message_id, fields in messages:
                try:
                    return parse(message_id, fields)
                except (KeyError, ValueError):
                    log.error("dropping malformed step message %s: %r", message_id, fields)
                    await self.ack(message_id)
        return None

    async def handle(self, message: StepMessage) -> None:
        async with self.sessions() as session, session.begin():
            acquired = await leases.acquire(session, message.run_id, self.name, self.config.lease)
        if not acquired:
            log.info("run %s is leased by another worker, skipping", message.run_id)
            await self.ack(message.message_id)
            return

        try:
            await self.execute(message)
        except LeaseLost:
            log.warning("lost lease on run %s, leaving message for redelivery", message.run_id)
            return
        except ConcurrencyError:
            log.info("run %s moved on without us, dropping duplicate", message.run_id)
            await self.release(message.run_id)
        await self.ack(message.message_id)

    async def execute(self, message: StepMessage) -> None:
        async with self.sessions() as session:
            state = replay(message.run_id, await events.load(session, message.run_id))

        if state.finished or state.current_step != message.step_id:
            await self.release(message.run_id)
            return

        async with self.sessions() as session, session.begin():
            started = await self.commit(
                session,
                state,
                [NewEvent(EventType.STEP_STARTED, {"step_id": message.step_id})],
                status="running",
                current_step=message.step_id,
            )
        for event in started:
            state.apply(event)

        try:
            result = await self.with_heartbeat(message.run_id, self.runner(state, message.step_id))
        except LeaseLost:
            raise
        except Exception as error:
            log.exception("step %s of run %s failed", message.step_id, message.run_id)
            reason = f"{type(error).__name__}: {error}"
            await self.finish(
                state,
                [
                    NewEvent(EventType.STEP_FAILED, {"step_id": message.step_id, "error": reason}),
                    NewEvent(EventType.RUN_FAILED, {"error": reason}),
                ],
                status="failed",
            )
            return

        completed = NewEvent(
            EventType.STEP_COMPLETED, {"step_id": message.step_id, "output": result.output}
        )
        async with self.sessions() as session, session.begin():
            if result.next_step:
                scheduled = schedule_step(session, message.run_id, result.next_step)
                await self.commit(
                    session,
                    state,
                    [completed, scheduled],
                    status="running",
                    current_step=result.next_step,
                    release=True,
                )
            else:
                finished = NewEvent(EventType.RUN_COMPLETED, {"output": result.output})
                await self.commit(
                    session,
                    state,
                    [completed, finished],
                    status="completed",
                    output=result.output,
                    release=True,
                )

    async def finish(self, state: RunState, new_events: list[NewEvent], status: str) -> None:
        async with self.sessions() as session, session.begin():
            await self.commit(session, state, new_events, status=status, release=True)

    async def commit(
        self,
        session: AsyncSession,
        state: RunState,
        new_events: list[NewEvent],
        *,
        status: str,
        current_step: str | None = None,
        output: Json | None = None,
        release: bool = False,
    ) -> list[RecordedEvent]:
        values: dict[str, Any] = {"status": status, "version": Run.version + 1}
        if current_step is not None:
            values["current_step"] = current_step
        if output is not None:
            values["output"] = output
        if release:
            values["lease_owner"] = None
            values["lease_expires_at"] = None

        fenced = await session.execute(
            update(Run)
            .where(Run.id == state.run_id, Run.lease_owner == self.name)
            .values(**values)
            .returning(Run.id)
        )
        if fenced.first() is None:
            raise LeaseLost(state.run_id, self.name)
        return await events.append(session, state.run_id, state.last_seq, new_events)

    async def with_heartbeat(self, run_id: uuid.UUID, step: Awaitable[StepResult]) -> StepResult:
        step_task = asyncio.ensure_future(step)
        heartbeat = asyncio.create_task(self.keep_lease(run_id))
        try:
            await asyncio.wait({step_task, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
            if heartbeat.done():
                step_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await step_task
                heartbeat.result()
            return step_task.result()
        finally:
            for task in (step_task, heartbeat):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def keep_lease(self, run_id: uuid.UUID) -> None:
        loop = asyncio.get_running_loop()
        last_renewed = loop.time()
        lease_seconds = self.config.lease.total_seconds()
        while True:
            await asyncio.sleep(self.config.heartbeat_seconds)
            try:
                async with self.sessions() as session, session.begin():
                    renewed = await leases.renew(session, run_id, self.name, self.config.lease)
            except Exception:
                log.warning("heartbeat for run %s failed", run_id, exc_info=True)
                if loop.time() - last_renewed >= lease_seconds:
                    raise LeaseLost(run_id, self.name) from None
                continue
            if not renewed:
                raise LeaseLost(run_id, self.name)
            last_renewed = loop.time()

    async def release(self, run_id: uuid.UUID) -> None:
        async with self.sessions() as session, session.begin():
            await leases.release(session, run_id, self.name)

    async def ack(self, message_id: str) -> None:
        await self.redis.xack(self.stream, GROUP, message_id)


def parse(message_id: str, fields: dict[str, str]) -> StepMessage:
    payload = json.loads(fields["payload"])
    return StepMessage(
        message_id=message_id,
        run_id=uuid.UUID(payload["run_id"]),
        step_id=str(payload["step_id"]),
    )
