import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import func, select

from agents.llm.connect import LazyGateway
from agents.llm.gateway import Gateway
from agents.llm.types import ModelUnavailable, Reply, Request, ToolMessage, ToolRequest, Usage
from agents.loop import Agent, run_agent
from agents.tools.send_email import send_email
from engine import events
from engine.config import Settings
from engine.connections import SessionFactory
from engine.db import SentEmail
from engine.events import EventType, RecordedEvent
from engine.retries import RetryPolicy
from engine.runs import create_run
from engine.tools import Toolbox
from engine.worker import CallLLM, Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from tests.integration.helpers import relaying, run_row, running, status_is, wait_until
from tests.integration.test_recovery import reaping

RECOVERING = WorkerConfig(
    lease=timedelta(seconds=1),
    heartbeat_seconds=0.3,
    block_ms=50,
    claim_idle_ms=1500,
    claim_every_seconds=0.1,
)


class Report(BaseModel):
    emails_sent: int


notifier = Agent("Email both people, then report.", Report, (send_email,))
flow = Workflow("notify")


@flow.step("notify", retry=RetryPolicy(max_attempts=3, base_seconds=0.05))
async def notify(ctx: StepContext) -> StepResult:
    result = await run_agent(ctx, notifier, "Tell Asha and Ben.")
    return StepResult(
        {**result.answer.model_dump(), "tokens": result.tokens, "cost_usd": result.cost_usd}
    )


def script(request: Request) -> Reply:
    """Two emails, one per turn, then the answer."""
    done = sum(isinstance(message, ToolMessage) for message in request.messages)
    usage = [Usage(model="claude-opus-5-6", input=1000, output=100)]
    if done == 2:
        text = json.dumps({"emails_sent": done})
        return Reply(provider="fake", model="fake", stop="done", text=text, usage=usage)
    args = {"to": ["asha@x.io", "ben@x.io"][done], "subject": "Hi", "body": "News."}
    call = ToolRequest(id=f"call-{done}", name="send_email", args=args)
    return Reply(provider="fake", model="fake", stop="tools", tool_calls=[call], usage=usage)


class FakeModel:
    name = "fake"

    def __init__(self, before: Callable[[int], Awaitable[None]] | None = None) -> None:
        self.calls = 0
        self.before = before

    async def complete(self, request: Request) -> Reply:
        self.calls += 1
        if self.before:
            await self.before(self.calls)
        return script(request)


def calling(model: FakeModel, tenants: list[str] | None = None) -> CallLLM:
    gateway = Gateway([model])

    async def call(tenant_id: str, request: dict[str, object]) -> dict[str, object]:
        if tenants is not None:
            tenants.append(tenant_id)
        reply = await gateway.complete(tenant_id, Request.model_validate(request))
        return reply.model_dump(mode="json")

    return call


def worker(sessions: SessionFactory, redis: Redis, llm: CallLLM | None = None) -> Worker:
    tools = Toolbox(send_email)
    if llm is None:
        return Worker(sessions, redis, Registry(flow), tools=tools, config=RECOVERING)
    return Worker(sessions, redis, Registry(flow), tools=tools, llm=llm, config=RECOVERING)


async def start(sessions: SessionFactory, tenant: str = "t1") -> uuid.UUID:
    async with sessions() as session, session.begin():
        return await create_run(session, flow, {}, tenant)


async def history(sessions: SessionFactory, run_id: uuid.UUID) -> list[RecordedEvent]:
    async with sessions() as session:
        return await events.load(session, run_id)


async def recipients(sessions: SessionFactory, run_id: uuid.UUID) -> list[str]:
    async with sessions() as session:
        rows = await session.scalars(select(SentEmail.recipient).where(SentEmail.run_id == run_id))
        return sorted(rows)


async def test_agent_runs_as_a_step_and_records_what_it_cost(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await start(sessions, "acme")
    tenants: list[str] = []
    async with (
        relaying(sessions, redis),
        running(worker(sessions, redis, calling(FakeModel(), tenants))),
    ):
        await wait_until(status_is(sessions, run_id, "completed"), seconds=30)

    output = (await run_row(sessions, run_id)).output
    assert output == {"emails_sent": 2, "tokens": 3300, "cost_usd": 0.018}
    assert await recipients(sessions, run_id) == ["asha@x.io", "ben@x.io"]
    assert tenants == ["acme"] * 3
    calls = [e.payload for e in await history(sessions, run_id) if e.type == EventType.LLM_CALLED]
    assert [(call["tokens_in"], call["tokens_out"], call["cost_usd"]) for call in calls] == [
        (1000, 100, 0.006)
    ] * 3
    assert len({call["prompt_hash"] for call in calls}) == 3


async def test_new_worker_repeats_neither_model_calls_nor_emails(
    sessions: SessionFactory, redis: Redis
) -> None:
    third_call = asyncio.Event()

    async def hang(call: int) -> None:
        if call == 3:
            # Long enough that the survivor takes over the message before the lease runs out. It
            # has to drop it then, which leaves the run to the reaper.
            await asyncio.sleep(RECOVERING.claim_idle_ms / 1000)
            third_call.set()
            await asyncio.Event().wait()

    run_id = await start(sessions)
    survivor = FakeModel()
    async with relaying(sessions, redis), reaping(sessions):
        doomed = worker(sessions, redis, calling(FakeModel(hang)))
        crashed = asyncio.create_task(doomed.run(asyncio.Event()))
        await asyncio.wait_for(third_call.wait(), 30)
        crashed.cancel()
        await asyncio.gather(crashed, return_exceptions=True)

        async with running(worker(sessions, redis, calling(survivor))):
            await wait_until(status_is(sessions, run_id, "completed"), seconds=30)

    assert survivor.calls == 1
    assert await recipients(sessions, run_id) == ["asha@x.io", "ben@x.io"]
    types = [event.type for event in await history(sessions, run_id)]
    assert types.count(EventType.LLM_CALLED) == 3
    assert types.count(EventType.STEP_STARTED) == 2


async def test_model_outage_retries_the_step_from_where_it_stopped(
    sessions: SessionFactory, redis: Redis
) -> None:
    async def outage(call: int) -> None:
        if call == 3:
            raise ModelUnavailable("overloaded")

    run_id = await start(sessions)
    model = FakeModel(outage)
    async with relaying(sessions, redis), running(worker(sessions, redis, calling(model))):
        await wait_until(status_is(sessions, run_id, "completed"), seconds=30)

    # Two good calls, the failed one, and that one again.
    assert model.calls == 4
    assert await recipients(sessions, run_id) == ["asha@x.io", "ben@x.io"]
    types = [event.type for event in await history(sessions, run_id)]
    assert types.count(EventType.STEP_FAILED) == 1


async def test_worker_without_a_model_fails_the_run_at_once(
    sessions: SessionFactory, redis: Redis
) -> None:
    run_id = await start(sessions)
    async with relaying(sessions, redis), running(worker(sessions, redis)):
        await wait_until(status_is(sessions, run_id, "failed"), seconds=30)
    last_two = (await history(sessions, run_id))[-2:]
    assert "no model configured" in last_two[1].payload["error"]
    assert last_two[0].payload["attempt"] == 1
    async with sessions() as session:
        assert not await session.scalar(
            select(func.count()).select_from(SentEmail).where(SentEmail.run_id == run_id)
        )


async def test_real_gateway_is_loaded_on_the_first_call(redis: Redis) -> None:
    lazy = LazyGateway(Settings(), redis)
    assert lazy.gateway is None
    lazy.load = lambda: Gateway([FakeModel()])  # type: ignore[method-assign]
    request = Request(system="", messages=[]).model_dump(mode="json")
    assert (await lazy("t1", request))["tokens_in"] == 1000
    assert lazy.gateway is not None
