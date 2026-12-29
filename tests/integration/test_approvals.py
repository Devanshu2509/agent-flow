import asyncio
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import PostgresDsn, RedisDsn
from redis.asyncio import Redis
from sqlalchemy import func, select, update

from agents.tools.send_email import send_email
from api.main import create_app
from engine import approvals
from engine.config import Settings
from engine.connections import SessionFactory
from engine.db import Approval, Run, SentEmail
from engine.events import EventType
from engine.reaper import requeue_stuck_runs
from engine.runs import create_run
from engine.tools import Toolbox
from engine.worker import Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from tests.integration.helpers import (
    history,
    publish,
    relaying,
    run_row,
    running,
    status_is,
    wait_until,
)
from tests.integration.test_agent import RECOVERING
from tests.integration.test_recovery import reaping

flow = Workflow("publish")


@flow.step("ask")
async def ask(ctx: StepContext) -> StepResult:
    """One email before the question and one after, to see what gets repeated."""
    for moment in ("before", "after"):
        if moment == "after":
            decision = await ctx.ask_person(
                "Publish?", {"title": "News"}, timedelta(seconds=ctx.input.get("wait", 3600))
            )
        email = {"to": f"{moment}@example.com", "subject": "Hi", "body": "News."}
        await ctx.call_tool("send_email", email)
    return StepResult({"status": decision.status, "by": decision.by, "comment": decision.comment})


def worker(sessions: SessionFactory, redis: Redis, config: WorkerConfig | None = None) -> Worker:
    config = config or WorkerConfig(block_ms=50)
    return Worker(sessions, redis, Registry(flow), tools=Toolbox(send_email), config=config)


async def waiting_run(
    sessions: SessionFactory, redis: Redis, tenant: str = "t1", wait: float = 3600
) -> uuid.UUID:
    async with sessions() as session, session.begin():
        run_id = await create_run(session, flow, {"wait": wait}, tenant)
    async with relaying(sessions, redis), running(worker(sessions, redis)):
        await wait_until(status_is(sessions, run_id, "waiting"), seconds=30)
    return run_id


async def approval_of(sessions: SessionFactory, run_id: uuid.UUID) -> Approval:
    async with sessions() as session:
        return (await session.scalars(select(Approval).where(Approval.run_id == run_id))).one()


async def decide(
    sessions: SessionFactory,
    run_id: uuid.UUID,
    verdict: approvals.Verdict = "approved",
    by: str = "Asha",
    tenant: str = "t1",
) -> Approval:
    approval = await approval_of(sessions, run_id)
    async with sessions() as session, session.begin():
        return await approvals.decide(session, approval.id, tenant, verdict, by, "ok by me")


async def finish(sessions: SessionFactory, redis: Redis, run_id: uuid.UUID) -> dict[str, object]:
    async with relaying(sessions, redis), running(worker(sessions, redis)):
        await wait_until(status_is(sessions, run_id, "completed"), seconds=30)
    return (await run_row(sessions, run_id)).output or {}


async def emails(sessions: SessionFactory, run_id: uuid.UUID) -> list[str]:
    async with sessions() as session:
        rows = await session.scalars(
            select(SentEmail.recipient)
            .where(SentEmail.run_id == run_id)
            .order_by(SentEmail.created_at)
        )
        return list(rows)


@pytest.mark.parametrize("verdict", ["approved", "rejected"])
async def test_run_waits_for_a_person_and_then_gets_the_answer(
    sessions: SessionFactory, redis: Redis, verdict: approvals.Verdict
) -> None:
    run_id = await waiting_run(sessions, redis)
    run = await run_row(sessions, run_id)
    assert (run.lease_owner, run.lease_expires_at) == (None, None)
    assert await emails(sessions, run_id) == ["before@example.com"]

    await decide(sessions, run_id, verdict)
    output = await finish(sessions, redis, run_id)
    assert output == {"status": verdict, "by": "Asha", "comment": "ok by me"}
    assert await emails(sessions, run_id) == ["before@example.com", "after@example.com"]


async def test_waiting_run_is_left_alone(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await waiting_run(sessions, redis)
    before = await history(sessions, run_id)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Run).where(Run.id == run_id).values(updated_at=func.now() - timedelta(days=3))
        )
        assert run_id not in await requeue_stuck_runs(session, timedelta(minutes=5))

    # The same message again, as if the worker had died before acknowledging it.
    message = f'{{"run_id": "{run_id}", "step_id": "ask", "attempt": 1}}'
    await redis.xadd("agentflow:steps", {"payload": message})
    async with running(worker(sessions, redis)):
        await asyncio.sleep(0.5)
    assert await history(sessions, run_id) == before


async def test_only_one_of_two_people_gets_to_decide(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await waiting_run(sessions, redis)
    results = await asyncio.gather(
        *(decide(sessions, run_id, "approved", f"yes-{n}") for n in range(4)),
        *(decide(sessions, run_id, "rejected", f"no-{n}") for n in range(4)),
        return_exceptions=True,
    )
    winner = await approval_of(sessions, run_id)
    decisions = [result for result in results if isinstance(result, Approval)]
    refused = [result for result in results if isinstance(result, approvals.ApprovalClosed)]
    # Four agree with the winner, and are told who that was. The other four are refused.
    assert {(approval.status, approval.decided_by) for approval in decisions} == {
        (winner.status, winner.decided_by)
    }
    assert (len(decisions), len(refused)) == (4, 4)
    assert (await history(sessions, run_id)).count(EventType.APPROVAL_DECIDED) == 1
    assert (await finish(sessions, redis, run_id))["by"] == winner.decided_by


async def test_unanswered_question_expires(sessions: SessionFactory, redis: Redis) -> None:
    run_id = await waiting_run(sessions, redis, wait=0.01)
    with pytest.raises(approvals.ApprovalClosed, match="expired"):
        await decide(sessions, run_id)
    async with sessions() as session:
        listed = await approvals.inbox(session, "t1", limit=1000)
    assert run_id not in {approval.run_id for approval in listed}

    async with reaping(sessions):
        output = await finish(sessions, redis, run_id)
    assert output == {"status": "expired", "by": None, "comment": None}


async def test_question_with_time_left_does_not_expire(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await waiting_run(sessions, redis)
    async with sessions() as session, session.begin():
        assert run_id not in await approvals.expire_overdue(session)


async def test_crash_after_approval_loses_and_repeats_nothing(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await waiting_run(sessions, redis)
    await decide(sessions, run_id)

    reached = asyncio.Event()

    async def die(*_: object) -> StepResult:
        reached.set()
        await asyncio.Event().wait()
        return StepResult()

    doomed_flow = Workflow("publish")
    doomed_flow.step("ask")(die)
    doomed = Worker(sessions, redis, Registry(doomed_flow), config=RECOVERING)
    async with relaying(sessions, redis), reaping(sessions):
        crashed = asyncio.create_task(doomed.run(asyncio.Event()))
        await asyncio.wait_for(reached.wait(), 30)
        crashed.cancel()
        await asyncio.gather(crashed, return_exceptions=True)
        async with running(worker(sessions, redis, RECOVERING)):
            await wait_until(status_is(sessions, run_id, "completed"), seconds=30)

    assert await emails(sessions, run_id) == ["before@example.com", "after@example.com"]
    types = await history(sessions, run_id)
    assert types.count(EventType.APPROVAL_REQUESTED) == 1
    assert types.count(EventType.STEP_STARTED) == 3


async def test_worker_that_lost_its_lease_cannot_ask(
    sessions: SessionFactory, redis: Redis
) -> None:
    stolen = Workflow("publish")

    @stolen.step("ask")
    async def lose_lease_then_ask(ctx: StepContext) -> StepResult:
        async with sessions() as session, session.begin():
            await session.execute(
                update(Run).where(Run.id == ctx.run_id).values(lease_owner="someone else")
            )
        await ctx.ask_person("Publish?", {})
        return StepResult()

    async with sessions() as session, session.begin():
        run_id = await create_run(session, stolen, {}, "t1")
    await publish(sessions, redis)
    async with running(Worker(sessions, redis, Registry(stolen), config=RECOVERING)):
        await asyncio.sleep(1)
    async with sessions() as session:
        asked = await session.scalar(
            select(func.count()).select_from(Approval).where(Approval.run_id == run_id)
        )
    assert asked == 0
    assert (await run_row(sessions, run_id)).status == "running"


@pytest.fixture
def api_settings(database_url: str, redis_url: str) -> Settings:
    return Settings(
        env="test",
        database_url=PostgresDsn(database_url),
        redis_url=RedisDsn(redis_url),
        api_keys={"key-one": "tenant-one", "key-two": "tenant-two"},
    )


async def test_approvals_over_http(
    sessions: SessionFactory, redis: Redis, api_settings: Settings
) -> None:
    run_id = await waiting_run(sessions, redis, "tenant-one")
    url = f"/approvals/{(await approval_of(sessions, run_id)).id}"
    yes = {"decision": "approved", "by": "Asha", "comment": "Looks right"}
    mine, theirs = {"X-API-Key": "key-one"}, {"X-API-Key": "key-two"}

    def visit() -> None:
        with TestClient(create_app(api_settings)) as client:
            assert client.get("/approvals").status_code == 401
            assert client.get("/approvals", headers={"X-API-Key": "nope"}).status_code == 401
            assert client.post(url, json=yes).status_code == 401

            assert client.get("/approvals", headers=theirs).json() == []
            assert client.post(url, json=yes, headers=theirs).status_code == 404

            [question] = client.get("/approvals", headers=mine).json()
            assert (question["run_id"], question["prompt"]) == (str(run_id), "Publish?")
            assert question["context"] == {"title": "News"}

            for wrong in ({}, {**yes, "by": ""}, {**yes, "decision": "expired"}):
                assert client.post(url, json=wrong, headers=mine).status_code == 422

            decided = client.post(url, json=yes, headers=mine)
            assert decided.status_code == 200
            assert (decided.json()["status"], decided.json()["decided_by"]) == ("approved", "Asha")
            assert client.post(url, json=yes, headers=mine).status_code == 200
            no = {"decision": "rejected", "by": "Ben"}
            refused = client.post(url, json=no, headers=mine)
            assert (refused.status_code, "approved" in refused.json()["detail"]) == (409, True)

            assert client.get("/approvals", headers=mine).json() == []
            [done] = client.get("/approvals?status=approved", headers=mine).json()
            assert done["comment"] == "Looks right"

    await asyncio.to_thread(visit)
    assert (await finish(sessions, redis, run_id))["comment"] == "Looks right"
