import json

from pydantic import BaseModel
from redis.asyncio import Redis

from agents.llm.types import Reply, Request, ToolMessage, ToolRequest
from agents.loop import Agent, run_agent
from engine import events
from engine.connections import SessionFactory
from engine.events import EventType, Json
from engine.runs import create_run
from engine.worker import Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from tests.integration.helpers import relaying, run_row, running, status_is, wait_until
from workflows import tools

ATTEMPTS = [
    ("sql_query", {"sql": "DELETE FROM orders"}),
    ("http_get", {"url": "https://example.com/orders"}),
    ("sql_query", {"sql": "SELECT count(*) FROM orders WHERE status = 'paid'"}),
]


class Paid(BaseModel):
    orders: int


async def try_each(tenant_id: str, request: Json) -> Json:
    done = [
        message
        for message in Request.model_validate(request).messages
        if isinstance(message, ToolMessage)
    ]
    if len(done) < len(ATTEMPTS):
        name, args = ATTEMPTS[len(done)]
        call = ToolRequest(id=f"call-{len(done)}", name=name, args=args)
        reply = Reply(provider="fake", model="fake", stop="tools", tool_calls=[call])
    else:
        assert [message.outputs[0].is_error for message in done] == [True, True, False]
        [[count]] = json.loads(done[-1].outputs[0].text)["rows"]
        text = Paid(orders=count).model_dump_json()
        reply = Reply(provider="fake", model="fake", stop="done", text=text)
    return reply.model_dump(mode="json")


async def test_agent_is_told_about_refusals_and_carries_on(
    sessions: SessionFactory, redis: Redis
) -> None:
    flow = Workflow("count_orders")
    agent = Agent(
        "Count the paid orders.", Paid, (tools.tools["sql_query"], tools.tools["http_get"])
    )

    @flow.step("count")
    async def count(ctx: StepContext) -> StepResult:
        return StepResult((await run_agent(ctx, agent, "How many?")).answer.model_dump())

    async with sessions() as session, session.begin():
        run_id = await create_run(session, flow, {})
    worker = Worker(
        sessions,
        redis,
        Registry(flow),
        tools=tools,
        llm=try_each,
        config=WorkerConfig(block_ms=50),
    )
    async with relaying(sessions, redis), running(worker):
        await wait_until(status_is(sessions, run_id, "completed"), seconds=30)

    assert (await run_row(sessions, run_id)).output == {"orders": 4}
    async with sessions() as session:
        history = await events.load(session, run_id)
    errors = [e.payload.get("error") for e in history if e.type == EventType.TOOL_RESULT]
    assert "not authorized" in str(errors[0])
    assert "Allowed sites: none" in str(errors[1])
    assert errors[2] is None
    assert [e.type for e in history].count(EventType.STEP_FAILED) == 0
