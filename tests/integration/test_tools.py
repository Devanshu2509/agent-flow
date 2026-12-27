import asyncio
import uuid

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select

from engine.connections import SessionFactory
from engine.db import SentEmail, ToolCall
from engine.events import Json
from engine.tools import (
    CallInfo,
    InvalidToolArgs,
    Tool,
    Toolbox,
    ToolCallContext,
    UnknownTool,
)
from tests.integration.helpers import new_run

ARGS = {"to": "a@x.io"}


class Recipient(BaseModel):
    to: str


class Mailer:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False
        self.sent = asyncio.Event()
        self.may_finish = asyncio.Event()
        self.may_finish.set()

    async def __call__(self, args: Recipient, call: ToolCallContext) -> Json:
        self.calls += 1
        call.session.add(
            SentEmail(
                run_id=call.info.run_id,
                idempotency_key=call.info.idempotency_key,
                recipient=args.to,
                subject="hi",
                body="",
            )
        )
        await call.session.flush()
        self.sent.set()
        await self.may_finish.wait()
        if self.fail:
            raise ConnectionError("smtp down")
        return {"call": self.calls}


def toolbox(mailer: Mailer) -> Toolbox:
    return Toolbox(Tool("send_email", "Send an email.", Recipient, mailer, side_effect=True))


async def call_info(sessions: SessionFactory) -> CallInfo:
    return CallInfo(await new_run(sessions), "a", uuid.uuid4().hex, "t1")


async def emails(sessions: SessionFactory, info: CallInfo) -> int:
    async with sessions() as session:
        count = await session.scalar(
            select(func.count()).select_from(SentEmail).where(SentEmail.run_id == info.run_id)
        )
    return int(count or 0)


async def tool_call(sessions: SessionFactory, info: CallInfo) -> ToolCall:
    async with sessions() as session:
        rows = await session.scalars(select(ToolCall).where(ToolCall.run_id == info.run_id))
        return rows.one()


async def test_repeating_a_finished_call_returns_the_stored_result(
    sessions: SessionFactory,
) -> None:
    # What a new worker does when the old one died before recording ToolResult.
    info = await call_info(sessions)
    mailer = Mailer()

    first = await toolbox(mailer).run(sessions, "send_email", ARGS, info)
    second = await toolbox(mailer).run(sessions, "send_email", ARGS, info)

    assert first == second == {"call": 1}
    assert mailer.calls == 1
    assert await emails(sessions, info) == 1
    assert (await tool_call(sessions, info)).attempts == 1


async def test_dying_mid_call_leaves_no_effect_behind(sessions: SessionFactory) -> None:
    info = await call_info(sessions)
    mailer = Mailer()
    mailer.may_finish.clear()

    doomed = asyncio.create_task(toolbox(mailer).run(sessions, "send_email", ARGS, info))
    await asyncio.wait_for(mailer.sent.wait(), 5)
    doomed.cancel()
    await asyncio.gather(doomed, return_exceptions=True)
    assert await emails(sessions, info) == 0
    assert (await tool_call(sessions, info)).status == "started"

    mailer.may_finish.set()
    await toolbox(mailer).run(sessions, "send_email", ARGS, info)

    assert await emails(sessions, info) == 1
    call = await tool_call(sessions, info)
    assert (call.status, call.attempts) == ("succeeded", 2)


async def test_failed_call_is_rolled_back_and_can_be_retried(sessions: SessionFactory) -> None:
    info = await call_info(sessions)
    mailer = Mailer()
    mailer.fail = True
    with pytest.raises(ConnectionError):
        await toolbox(mailer).run(sessions, "send_email", ARGS, info)
    assert await emails(sessions, info) == 0
    assert (await tool_call(sessions, info)).status == "failed"

    mailer.fail = False
    await toolbox(mailer).run(sessions, "send_email", ARGS, info)

    assert await emails(sessions, info) == 1
    assert (await tool_call(sessions, info)).status == "succeeded"


async def test_two_workers_making_the_same_call_send_one_email(sessions: SessionFactory) -> None:
    info = await call_info(sessions)
    mailer = Mailer()
    mailer.may_finish.clear()

    first = asyncio.create_task(toolbox(mailer).run(sessions, "send_email", ARGS, info))
    await asyncio.wait_for(mailer.sent.wait(), 5)
    second = asyncio.create_task(toolbox(mailer).run(sessions, "send_email", ARGS, info))
    await asyncio.sleep(0.3)
    assert not second.done()

    mailer.may_finish.set()
    assert await asyncio.wait_for(first, 5) == {"call": 1}
    assert await asyncio.wait_for(second, 5) == {"call": 1}
    assert await emails(sessions, info) == 1


async def test_bad_calls_never_reach_the_tool(sessions: SessionFactory) -> None:
    info = await call_info(sessions)
    mailer = Mailer()

    with pytest.raises(UnknownTool):
        await toolbox(mailer).run(sessions, "launch_rocket", {}, info)
    with pytest.raises(InvalidToolArgs):
        await toolbox(mailer).run(sessions, "send_email", {"recipient": "a@x.io"}, info)

    assert mailer.calls == 0


def test_schemas_use_the_mcp_shape() -> None:
    [schema] = toolbox(Mailer()).schemas()

    assert schema["name"] == "send_email"
    assert schema["inputSchema"]["required"] == ["to"]
