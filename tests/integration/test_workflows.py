import asyncio
from datetime import timedelta

from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import select

from engine import events
from engine.connections import SessionFactory
from engine.db import SentEmail, Ticket
from engine.events import EventType, Json
from engine.runs import create_run
from engine.tools import Tool, Toolbox, ToolCallContext
from engine.worker import Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from tests.integration.helpers import relaying, run_row, running, status_is, wait_until
from workflows import registry, tools


class Charge(BaseModel):
    amount: int


async def test_ticket_intake_runs_end_to_end(sessions: SessionFactory, redis: Redis) -> None:
    async with sessions() as session, session.begin():
        run_id = await create_run(session, registry.workflows["ticket_intake"], {"email": "a@x.io"})

    worker = Worker(sessions, redis, registry, tools=tools, config=WorkerConfig(block_ms=50))
    async with relaying(sessions, redis), running(worker):
        await wait_until(status_is(sessions, run_id, "completed"), seconds=30)

    output = (await run_row(sessions, run_id)).output
    assert output is not None
    assert output["queue"] in {"priority", "standard"}
    assert len(output["reference"]) == 36
    async with sessions() as session:
        email = (await session.scalars(select(SentEmail).where(SentEmail.run_id == run_id))).one()
        ticket = (await session.scalars(select(Ticket).where(Ticket.run_id == run_id))).one()
    assert output["email_id"] == str(email.id)
    assert output["ticket_id"] == str(ticket.id)


async def test_crash_after_tool_call_reuses_recorded_values(
    sessions: SessionFactory, redis: Redis
) -> None:
    charges: list[str] = []
    started = asyncio.Event()

    async def charge(args: Charge, call: ToolCallContext) -> Json:
        charges.append(call.info.idempotency_key)
        return {"charged": args.amount}

    toolbox = Toolbox(Tool("charge", "Charge a card.", Charge, charge))

    flow = Workflow("payment")

    @flow.step("pay")
    async def pay(ctx: StepContext) -> StepResult:
        reference = await ctx.uuid()
        receipt = await ctx.call_tool("charge", {"amount": 40})
        if not started.is_set():
            started.set()
            await asyncio.Event().wait()
        return StepResult({"reference": str(reference), **receipt})

    async with sessions() as session, session.begin():
        run_id = await create_run(session, flow, {})

    lease = timedelta(seconds=1)
    payments = Registry(flow)
    doomed = Worker(
        sessions,
        redis,
        payments,
        tools=toolbox,
        config=WorkerConfig(lease=lease, heartbeat_seconds=0.3, block_ms=50),
    )
    survivor = Worker(
        sessions,
        redis,
        payments,
        tools=toolbox,
        config=WorkerConfig(
            lease=lease,
            heartbeat_seconds=0.3,
            block_ms=50,
            claim_idle_ms=1500,
            claim_every_seconds=0.1,
        ),
    )

    async with relaying(sessions, redis):
        crashed = asyncio.create_task(doomed.run(asyncio.Event()))
        await asyncio.wait_for(started.wait(), 5)
        crashed.cancel()
        await asyncio.gather(crashed, return_exceptions=True)

        async with running(survivor):
            await wait_until(status_is(sessions, run_id, "completed"))

    async with sessions() as session:
        history = await events.load(session, run_id)
    [marker] = [e for e in history if e.type == EventType.MARKER_RECORDED]
    output = (await run_row(sessions, run_id)).output

    assert len(charges) == 1
    assert output == {"reference": marker.payload["value"], "charged": 40}
    assert [e.type for e in history].count(EventType.STEP_STARTED) == 2
