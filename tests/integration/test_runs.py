import asyncio
import uuid

import pytest
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import func, select

from agents.tools.send_email import send_email
from engine import approvals, events
from engine.connections import SessionFactory
from engine.db import OutboxMessage, Run, SentEmail
from engine.events import EventType, Json
from engine.retries import RetryPolicy
from engine.runs import (
    KeyReused,
    RunConflict,
    RunNotFound,
    cancel_run,
    create_run,
    create_run_once,
    list_runs,
    resume_run,
)
from engine.state import replay
from engine.tools import Tool, Toolbox, ToolCallContext, ToolError
from engine.worker import Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from tests.integration.helpers import history, relaying, run_row, running, status_is, wait_until
from tests.integration.test_approvals import approval_of, waiting_run

simple = Workflow("simple")


class NoInput(BaseModel):
    pass


@simple.step("only")
async def only(ctx: StepContext) -> StepResult:
    return StepResult({"done": True})


async def begin(sessions: SessionFactory, flow: Workflow, input: Json | None = None) -> uuid.UUID:
    async with sessions() as session, session.begin():
        return await create_run(session, flow, input or {}, "t1")


async def start_once(
    sessions: SessionFactory, key: str, input: Json, tenant: str = "t1", flow: Workflow = simple
) -> tuple[uuid.UUID, bool]:
    async with sessions() as session, session.begin():
        return await create_run_once(session, flow, input, tenant, key)


async def cancel(sessions: SessionFactory, run_id: uuid.UUID, tenant: str = "t1") -> None:
    async with sessions() as session, session.begin():
        await cancel_run(session, run_id, tenant)


async def resume(sessions: SessionFactory, run_id: uuid.UUID, tenant: str = "t1") -> None:
    async with sessions() as session, session.begin():
        await resume_run(session, run_id, tenant)


async def test_same_key_at_once_starts_one_run(sessions: SessionFactory) -> None:
    key = uuid.uuid4().hex
    answers = await asyncio.gather(*(start_once(sessions, key, {"n": 1}) for _ in range(10)))
    assert len({run_id for run_id, _ in answers}) == 1
    assert sorted(new for _, new in answers) == [False] * 9 + [True]
    run_id = answers[0][0]
    async with sessions() as session:
        queued = await session.scalar(
            select(func.count())
            .select_from(OutboxMessage)
            .where(OutboxMessage.payload["run_id"].astext == str(run_id))
        )
    assert queued == 1
    assert await history(sessions, run_id) == ["RunCreated", "StepScheduled"]


async def test_key_belongs_to_one_request_and_one_tenant(sessions: SessionFactory) -> None:
    key = uuid.uuid4().hex
    mine, _ = await start_once(sessions, key, {"n": 1})
    with pytest.raises(KeyReused):
        await start_once(sessions, key, {"n": 2})
    other = Workflow("other")
    other.step("only")(only)
    with pytest.raises(KeyReused):
        await start_once(sessions, key, {"n": 1}, flow=other)
    theirs, new = await start_once(sessions, key, {"n": 2}, "t2")
    assert new
    assert theirs != mine


async def test_pages_have_no_gaps_or_repeats(sessions: SessionFactory) -> None:
    tenant = uuid.uuid4().hex
    created: list[uuid.UUID] = []
    # Runs made in one transaction share their created_at, so only the id tells them apart.
    for _ in range(3):
        async with sessions() as session, session.begin():
            created += [await create_run(session, simple, {}, tenant) for _ in range(3)]

    seen: list[uuid.UUID] = []
    after = None
    while True:
        async with sessions() as session:
            page = await list_runs(session, tenant, after=after, limit=2)
        if not page:
            break
        seen += [run.id for run, _ in page]
        after = (page[-1][0].created_at, page[-1][0].id)
        async with sessions() as session, session.begin():
            await create_run(session, simple, {}, tenant)

    assert len(seen) == 9
    assert set(seen) == set(created)
    assert set(seen[:3]) == set(created[-3:])


async def test_cancel_stops_a_step_that_is_running(sessions: SessionFactory, redis: Redis) -> None:
    slow = Workflow("slow")
    started, stopped = asyncio.Event(), asyncio.Event()

    @slow.step("wait")
    async def wait(ctx: StepContext) -> StepResult:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()
        return StepResult()

    run_id = await begin(sessions, slow)
    config = WorkerConfig(heartbeat_seconds=0.1, block_ms=50)
    async with (
        relaying(sessions, redis),
        running(Worker(sessions, redis, Registry(slow), config=config)),
    ):
        await asyncio.wait_for(started.wait(), 10)
        await cancel(sessions, run_id)
        await asyncio.wait_for(stopped.wait(), 5)
        await cancel(sessions, run_id)

    run = await run_row(sessions, run_id)
    assert (run.status, run.lease_owner) == ("cancelled", None)
    assert (await history(sessions, run_id))[-2:] == ["StepStarted", "RunCancelled"]


async def test_cancelled_step_cannot_start_another_tool_call(
    sessions: SessionFactory, redis: Redis
) -> None:
    flow = Workflow("mailer")
    tried = asyncio.Event()

    @flow.step("send")
    async def send(ctx: StepContext) -> StepResult:
        await cancel(sessions, ctx.run_id)
        tried.set()
        await ctx.call_tool("send_email", {"to": "a@example.com", "subject": "Hi", "body": "Hi"})
        return StepResult()

    run_id = await begin(sessions, flow)
    worker = Worker(sessions, redis, Registry(flow), tools=Toolbox(send_email))
    async with relaying(sessions, redis), running(worker):
        await asyncio.wait_for(tried.wait(), 10)
        await asyncio.sleep(1)
    assert await sent(sessions, run_id) == 0
    assert (await history(sessions, run_id))[-1] == "RunCancelled"


async def test_cancel_at_any_moment_leaves_a_clean_log(
    sessions: SessionFactory, redis: Redis
) -> None:
    flow = Workflow("busy")

    @flow.step("work")
    async def work(ctx: StepContext) -> StepResult:
        for _ in range(4):
            await ctx.uuid()
        return StepResult({"done": True})

    run_ids = [await begin(sessions, flow) for _ in range(40)]

    async def cancel_later(number: int, run_id: uuid.UUID) -> bool:
        await asyncio.sleep(number * 0.02)
        try:
            await cancel(sessions, run_id)
        except RunConflict:
            return False
        return True

    config = WorkerConfig(block_ms=50)
    workers = [Worker(sessions, redis, Registry(flow), config=config) for _ in range(2)]
    async with relaying(sessions, redis), running(workers[0]), running(workers[1]):
        cancelled = await asyncio.gather(*(cancel_later(*pair) for pair in enumerate(run_ids)))
        await asyncio.sleep(0.5)

    assert any(cancelled)
    for run_id, was_cancelled in zip(run_ids, cancelled, strict=True):
        async with sessions() as session:
            state = replay(run_id, await events.load(session, run_id))
        expected = "cancelled" if was_cancelled else "completed"
        assert state.status == (await run_row(sessions, run_id)).status == expected


async def test_question_of_a_cancelled_run_is_closed(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await waiting_run(sessions, redis)
    await cancel(sessions, run_id)
    approval = await approval_of(sessions, run_id)
    async with sessions() as session:
        open_now = await approvals.inbox(session, "t1", limit=1000)
    assert approval.id not in {question.id for question in open_now}
    with pytest.raises(approvals.ApprovalClosed, match="no longer waiting"):
        async with sessions() as session, session.begin():
            await approvals.decide(session, approval.id, "t1", "approved", "Asha")
    assert (await history(sessions, run_id))[-1] == "RunCancelled"


async def sent(sessions: SessionFactory, run_id: uuid.UUID) -> int:
    async with sessions() as session:
        count = await session.scalar(
            select(func.count()).select_from(SentEmail).where(SentEmail.run_id == run_id)
        )
    return count or 0


async def test_failed_run_continues_without_repeating_work(
    sessions: SessionFactory, redis: Redis
) -> None:
    flow = Workflow("announce")
    calls = {"first": 0, "model": 0, "second": 0}
    broken = True

    @flow.step("first")
    async def first(ctx: StepContext) -> StepResult:
        calls["first"] += 1
        return StepResult(next_step="second")

    @flow.step("second", retry=RetryPolicy(max_attempts=2, base_seconds=0.01))
    async def second(ctx: StepContext) -> StepResult:
        calls["second"] += 1
        written = await ctx.call_llm({"prompt": "Say hi"})
        await ctx.call_tool(
            "send_email", {"to": "a@example.com", "subject": "Hi", "body": written["text"]}
        )
        if broken:
            raise RuntimeError("bug")
        return StepResult({"said": written["text"]})

    async def model(tenant_id: str, request: Json) -> Json:
        calls["model"] += 1
        return {"text": f"Hi number {calls['model']}"}

    run_id = await begin(sessions, flow)
    config = WorkerConfig(block_ms=50)
    worker = Worker(
        sessions, redis, Registry(flow), tools=Toolbox(send_email), llm=model, config=config
    )
    async with relaying(sessions, redis), running(worker):
        await wait_until(status_is(sessions, run_id, "failed"), seconds=20)
        # Still broken, so it uses up a second set of attempts.
        await resume(sessions, run_id)
        await wait_until(status_is(sessions, run_id, "failed"), seconds=20)
        assert calls == {"first": 1, "model": 1, "second": 4}
        broken = False
        await resume(sessions, run_id)
        await wait_until(status_is(sessions, run_id, "completed"), seconds=20)

    assert calls == {"first": 1, "model": 1, "second": 5}
    assert (await run_row(sessions, run_id)).output == {"said": "Hi number 1"}
    assert await sent(sessions, run_id) == 1
    assert (await history(sessions, run_id)).count(EventType.RUN_RESUMED) == 2


async def test_resuming_makes_a_refused_tool_call_again(
    sessions: SessionFactory, redis: Redis
) -> None:
    tries = 0

    async def refuse_once(_: NoInput, call: ToolCallContext) -> Json:
        nonlocal tries
        tries += 1
        if tries == 1:
            raise ToolError("account is locked")
        return {"ok": True}

    flow = Workflow("charge")

    @flow.step("charge")
    async def charge(ctx: StepContext) -> StepResult:
        return StepResult(await ctx.call_tool("charge", {}))

    tools = Toolbox(Tool("charge", "Charges.", NoInput, refuse_once, side_effect=True))
    run_id = await begin(sessions, flow)
    config = WorkerConfig(block_ms=50)
    async with (
        relaying(sessions, redis),
        running(Worker(sessions, redis, Registry(flow), tools=tools, config=config)),
    ):
        await wait_until(status_is(sessions, run_id, "failed"), seconds=20)
        await resume(sessions, run_id)
        await wait_until(status_is(sessions, run_id, "completed"), seconds=20)
    assert (await run_row(sessions, run_id)).output == {"ok": True}


async def fail(sessions: SessionFactory, run_id: uuid.UUID) -> None:
    async with sessions() as session, session.begin():
        await events.append(
            session, run_id, 2, [events.NewEvent(EventType.RUN_FAILED, {"error": "no"})]
        )
        run = await session.get_one(Run, run_id)
        run.status = "failed"


async def test_resuming_twice_at_once_happens_once(sessions: SessionFactory) -> None:
    run_id = await begin(sessions, simple)
    with pytest.raises(RunConflict, match="pending"):
        await resume(sessions, run_id)
    await fail(sessions, run_id)
    results = await asyncio.gather(
        *(resume(sessions, run_id) for _ in range(5)), return_exceptions=True
    )
    assert results.count(None) == 1
    assert sum(isinstance(result, RunConflict) for result in results) == 4
    assert (await history(sessions, run_id)).count(EventType.RUN_RESUMED) == 1


async def test_other_tenants_cannot_touch_a_run(sessions: SessionFactory) -> None:
    run_id = await begin(sessions, simple)
    for action in (cancel, resume):
        with pytest.raises(RunNotFound):
            await action(sessions, run_id, "t2")
    assert await history(sessions, run_id) == ["RunCreated", "StepScheduled"]
