import asyncio
import json
import uuid

from redis.asyncio import Redis

from engine import events
from engine.connections import SessionFactory
from engine.events import EventType, RecordedEvent
from engine.outbox import DLQ_STREAM, STEPS_STREAM
from engine.retries import PermanentError, RetryPolicy
from engine.worker import Worker, WorkerConfig
from engine.workflow import StepContext, StepResult
from tests.integration.helpers import (
    new_run,
    publish,
    relaying,
    running,
    status_is,
    steps,
    stream_payloads,
    wait_until,
)

QUICK = RetryPolicy(max_attempts=3, base_seconds=0.05, max_seconds=0.1)


def config(retry: RetryPolicy = QUICK, timeout: float = 5.0) -> WorkerConfig:
    return WorkerConfig(
        heartbeat_seconds=0.1, block_ms=50, retry=retry, step_timeout_seconds=timeout
    )


async def recorded(sessions: SessionFactory, run_id: uuid.UUID) -> list[RecordedEvent]:
    async with sessions() as session:
        return await events.load(session, run_id)


def of_type(history: list[RecordedEvent], type: EventType) -> list[RecordedEvent]:
    return [event for event in history if event.type == type]


async def test_flaky_step_succeeds_on_a_later_attempt(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await new_run(sessions)

    async def flaky(ctx: StepContext) -> StepResult:
        if ctx.attempt < 3:
            raise ConnectionError("upstream 503")
        return StepResult(output={"attempt": ctx.attempt})

    async with (
        relaying(sessions, redis),
        running(Worker(sessions, redis, steps(flaky), config=config())),
    ):
        await wait_until(status_is(sessions, run_id, "completed"))

    history = await recorded(sessions, run_id)
    assert [e.payload["attempt"] for e in of_type(history, EventType.STEP_STARTED)] == [1, 2, 3]
    assert [e.payload["will_retry"] for e in of_type(history, EventType.STEP_FAILED)] == [
        True,
        True,
    ]
    assert history[-1].type == EventType.RUN_COMPLETED
    assert history[-1].payload["output"] == {"attempt": 3}


async def test_exhausted_retries_fail_the_run_and_dead_letter_it(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await new_run(sessions)

    async def always_broken(ctx: StepContext) -> StepResult:
        raise ConnectionError("still down")

    async def dead_lettered() -> bool:
        return await redis.xlen(DLQ_STREAM) == 1

    worker = Worker(sessions, redis, steps(always_broken), config=config())
    async with relaying(sessions, redis), running(worker):
        await wait_until(status_is(sessions, run_id, "failed"))
        await wait_until(dead_lettered)

    history = await recorded(sessions, run_id)
    assert len(of_type(history, EventType.STEP_STARTED)) == 3
    assert of_type(history, EventType.STEP_FAILED)[-1].payload["will_retry"] is False
    assert history[-1].type == EventType.RUN_FAILED

    [dead] = await stream_payloads(redis, DLQ_STREAM)
    assert dead["run_id"] == str(run_id)
    assert dead["attempt"] == 3


async def test_permanent_error_skips_retries(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)

    async def bad_input(ctx: StepContext) -> StepResult:
        raise PermanentError("ticket has no body")

    async with (
        relaying(sessions, redis),
        running(Worker(sessions, redis, steps(bad_input), config=config())),
    ):
        await wait_until(status_is(sessions, run_id, "failed"))

    history = await recorded(sessions, run_id)
    assert len(of_type(history, EventType.STEP_STARTED)) == 1
    assert history[-1].type == EventType.RUN_FAILED


async def test_slow_step_times_out_and_is_retried(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)

    async def slow_first_time(ctx: StepContext) -> StepResult:
        if ctx.attempt == 1:
            await asyncio.sleep(5)
        return StepResult()

    worker = Worker(sessions, redis, steps(slow_first_time), config=config(timeout=0.2))
    async with relaying(sessions, redis), running(worker):
        await wait_until(status_is(sessions, run_id, "completed"))

    [failure] = of_type(await recorded(sessions, run_id), EventType.STEP_FAILED)
    assert failure.payload["error"].startswith("TimeoutError")


async def test_old_attempt_messages_are_ignored(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await new_run(sessions)
    calls = 0

    async def fails(ctx: StepContext) -> StepResult:
        nonlocal calls
        calls += 1
        raise ConnectionError("try later")

    async def retry_scheduled() -> bool:
        return (await recorded(sessions, run_id))[-1].type == EventType.STEP_SCHEDULED

    slow_retry = RetryPolicy(max_attempts=3, base_seconds=600, max_seconds=600)
    async with running(Worker(sessions, redis, steps(fails), config=config(retry=slow_retry))):
        await publish(sessions, redis)
        await wait_until(retry_scheduled)

        stale = {"run_id": str(run_id), "step_id": "a", "attempt": 1}
        await redis.xadd(STEPS_STREAM, {"payload": json.dumps(stale)})
        await wait_until(lambda: drained(redis))

    assert calls == 1
    history = await recorded(sessions, run_id)
    assert history[-1].type == EventType.STEP_SCHEDULED
    assert history[-1].payload["attempt"] == 2


async def drained(redis: Redis) -> bool:
    [group] = await redis.xinfo_groups(STEPS_STREAM)
    return bool(group["pending"] == 0 and group["lag"] == 0)
