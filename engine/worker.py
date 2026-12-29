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
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from engine import approvals, events, leases
from engine.config import get_settings
from engine.connections import (
    SessionFactory,
    create_db_engine,
    create_redis,
    create_session_factory,
)
from engine.db import Run
from engine.events import ConcurrencyError, EventType, Json, NewEvent, RecordedEvent
from engine.leases import LeaseLost
from engine.outbox import DLQ_STREAM, STEPS_STREAM, enqueue
from engine.relay import wait_or_stop
from engine.retries import PermanentError, RetryPolicy
from engine.runs import schedule_step
from engine.state import RunState, replay
from engine.tools import CallInfo, Toolbox
from engine.workflow import Pause, Step, StepContext, StepResult, StepSource

log = logging.getLogger(__name__)

GROUP = "workers"

CallLLM = Callable[[str, Json], Awaitable[Json]]


@dataclass(frozen=True)
class WorkerConfig:
    lease: timedelta = timedelta(seconds=30)
    heartbeat_seconds: float = 10.0
    block_ms: int = 1000
    max_backoff_seconds: float = 5.0
    step_timeout_seconds: float = 300.0
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    claim_idle_ms: int = 60_000
    claim_every_seconds: float = 15.0


@dataclass(frozen=True)
class StepMessage:
    message_id: str
    run_id: uuid.UUID
    step_id: str
    attempt: int = 1


Entries = list[tuple[str, dict[str, str]]]


def worker_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


async def no_llm(tenant_id: str, request: Json) -> Json:
    raise PermanentError("this worker has no model configured")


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
        steps: StepSource,
        *,
        tools: Toolbox | None = None,
        llm: CallLLM = no_llm,
        name: str | None = None,
        config: WorkerConfig | None = None,
        stream: str = STEPS_STREAM,
    ) -> None:
        self.sessions = sessions
        self.redis = redis
        self.steps = steps
        self.tools = tools or Toolbox()
        self.llm = llm
        self.name = name or worker_name()
        self.config = config or WorkerConfig()
        self.stream = stream
        self.next_claim = 0.0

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
        loop = asyncio.get_running_loop()
        if loop.time() >= self.next_claim:
            claimed = await self.claim_stale()
            if claimed:
                return claimed
            self.next_claim = loop.time() + self.config.claim_every_seconds

        response = await self.redis.xreadgroup(
            GROUP, self.name, {self.stream: ">"}, count=1, block=self.config.block_ms
        )
        streams = cast(list[tuple[str, Entries]], response or [])
        for _, entries in streams:
            return await self.first_valid(entries)
        return None

    async def claim_stale(self) -> StepMessage | None:
        response = await self.redis.xautoclaim(
            self.stream,
            GROUP,
            self.name,
            min_idle_time=self.config.claim_idle_ms,
            start_id="0-0",
            count=1,
        )
        entries = cast(Entries, response[1])
        if entries:
            log.info("claimed stale message %s from a dead or stuck worker", entries[0][0])
        return await self.first_valid(entries)

    async def first_valid(self, entries: Entries) -> StepMessage | None:
        for message_id, fields in entries:
            try:
                return parse(message_id, fields)
            except (KeyError, ValueError, TypeError):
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
            tenant_id = (
                await session.scalars(select(Run.tenant_id).where(Run.id == message.run_id))
            ).one()

        if (
            state.finished
            or state.current_step != message.step_id
            or state.attempt != message.attempt
        ):
            await self.release(message.run_id)
            return

        async with self.sessions() as session, session.begin():
            started = await self.commit(
                session,
                state,
                [
                    NewEvent(
                        EventType.STEP_STARTED,
                        {"step_id": message.step_id, "attempt": message.attempt},
                    )
                ],
                status="running",
                current_step=message.step_id,
            )
        for event in started:
            state.apply(event)

        retry = self.config.retry
        try:
            step = self.steps.step(state.workflow, message.step_id)
            retry = step.retry or retry
            result = await self.with_heartbeat(
                message.run_id, self.run_step(step, state, tenant_id)
            )
        except (LeaseLost, ConcurrencyError):
            raise
        except Exception as error:
            await self.fail(state, message, error, retry)
            return

        if isinstance(result, Pause):
            await self.wait_for_person(state, message, result)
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

    async def wait_for_person(self, state: RunState, message: StepMessage, question: Pause) -> None:
        """Gives the run up completely. The decision schedules the step again."""
        async with self.sessions() as session, session.begin():
            if not await leases.renew(session, message.run_id, self.name, self.config.lease):
                raise LeaseLost(message.run_id, self.name)
            asked = await approvals.request(session, message.run_id, message.step_id, question)
            await self.commit(session, state, [asked], status="waiting", release=True)

    async def run_step(self, step: Step, state: RunState, tenant_id: str) -> StepResult | Pause:
        async def record(new_events: list[NewEvent]) -> None:
            async with self.sessions() as session, session.begin():
                recorded = await self.commit(session, state, new_events, status="running")
            for event in recorded:
                state.apply(event)

        step_id = state.current_step or ""

        async def run_tool(name: str, args: Json, key: str) -> Json:
            info = CallInfo(state.run_id, step_id, key, tenant_id)
            return await self.tools.run(self.sessions, name, args, info)

        async def run_llm(request: Json) -> Json:
            return await self.llm(tenant_id, request)

        ctx = StepContext(state, step_id, record, run_tool, run_llm)
        timeout = step.timeout_seconds or self.config.step_timeout_seconds
        try:
            return await asyncio.wait_for(step.fn(ctx), timeout)
        except Pause as question:
            return question

    async def fail(
        self, state: RunState, message: StepMessage, error: Exception, policy: RetryPolicy
    ) -> None:
        retry = policy.should_retry(message.attempt, error)
        reason = f"{type(error).__name__}: {error}"
        log.warning(
            "step %s of run %s failed on attempt %d (%s)%s",
            message.step_id,
            message.run_id,
            message.attempt,
            reason,
            ", retrying" if retry else "",
            exc_info=not retry,
        )
        failed = NewEvent(
            EventType.STEP_FAILED,
            {
                "step_id": message.step_id,
                "attempt": message.attempt,
                "error": reason,
                "will_retry": retry,
            },
        )
        async with self.sessions() as session, session.begin():
            if retry:
                scheduled = schedule_step(
                    session,
                    message.run_id,
                    message.step_id,
                    message.attempt + 1,
                    policy.delay(message.attempt),
                )
                await self.commit(
                    session, state, [failed, scheduled], status="running", release=True
                )
                return

            dead = {
                "run_id": str(message.run_id),
                "step_id": message.step_id,
                "attempt": message.attempt,
                "error": reason,
            }
            enqueue(session, DLQ_STREAM, dead)
            run_failed = NewEvent(EventType.RUN_FAILED, {"error": reason})
            await self.commit(session, state, [failed, run_failed], status="failed", release=True)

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

    async def with_heartbeat[Result](self, run_id: uuid.UUID, step: Awaitable[Result]) -> Result:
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
        attempt=int(payload.get("attempt", 1)),
    )


async def main() -> None:
    from agents.llm.connect import LazyGateway
    from workflows import registry, tools
    from workflows.scripted import scripted_model

    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    config = WorkerConfig(
        lease=timedelta(seconds=settings.lease_seconds),
        heartbeat_seconds=settings.heartbeat_seconds,
        claim_idle_ms=int(settings.claim_idle_seconds * 1000),
        claim_every_seconds=settings.claim_every_seconds,
    )
    db = create_db_engine(settings)
    redis = create_redis(settings)
    worker = Worker(
        create_session_factory(db),
        redis,
        registry,
        tools=tools,
        llm=LazyGateway(settings, redis) if settings.llm == "live" else scripted_model,
        config=config,
    )
    log.info("worker %s started", worker.name)
    try:
        await worker.run(asyncio.Event())
    finally:
        await redis.aclose()
        await db.dispose()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
