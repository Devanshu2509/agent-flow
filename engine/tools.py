import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from engine.connections import SessionFactory
from engine.db import ToolCall
from engine.events import Json
from engine.retries import PermanentError

log = logging.getLogger(__name__)


class ToolError(PermanentError):
    """The call itself was wrong, so repeating it won't help. Agents get to see the message."""


class UnknownTool(ToolError):
    pass


class InvalidToolArgs(ToolError):
    pass


@dataclass(frozen=True)
class CallInfo:
    run_id: uuid.UUID
    step_id: str
    idempotency_key: str
    tenant_id: str


@dataclass(frozen=True)
class ToolCallContext:
    info: CallInfo
    session: AsyncSession


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input: type[BaseModel]
    fn: Callable[[Any, ToolCallContext], Awaitable[Json]]
    side_effect: bool = False

    def schema(self) -> Json:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input.model_json_schema(),
        }


class Toolbox:
    def __init__(self, *tools: Tool) -> None:
        self.tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self.tools:
                raise ValueError(f"tool {tool.name} registered twice")
            self.tools[tool.name] = tool

    def schemas(self) -> list[Json]:
        return [tool.schema() for tool in self.tools.values()]

    async def run(self, sessions: SessionFactory, name: str, args: Json, info: CallInfo) -> Json:
        tool = self.tools.get(name)
        if tool is None:
            raise UnknownTool(f"no tool named {name!r}")
        try:
            parsed = tool.input.model_validate(args)
        except ValidationError as error:
            raise InvalidToolArgs(f"{name}: {describe(error)}") from error

        if tool.side_effect:
            return await run_once(sessions, tool, args, parsed, info)
        async with sessions() as session:
            return await tool.fn(parsed, ToolCallContext(info, session))


def describe(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, problem['loc'])) or 'input'}: {problem['msg']}"
        for problem in error.errors()
    )


async def run_once(
    sessions: SessionFactory, tool: Tool, args: Json, parsed: BaseModel, info: CallInfo
) -> Json:
    async with sessions() as session, session.begin():
        await claim(session, tool, args, info)

    try:
        # The effect and its "succeeded" mark commit together, and the row lock makes a second
        # worker wait here until the first one has finished or died.
        async with sessions() as session, session.begin():
            call = (
                await session.scalars(
                    select(ToolCall)
                    .where(ToolCall.idempotency_key == info.idempotency_key)
                    .with_for_update()
                )
            ).one()
            if call.status == "succeeded":
                return call.response or {}
            result = await tool.fn(parsed, ToolCallContext(info, session))
            call.status = "succeeded"
            call.response = result
            return result
    except Exception:
        await mark_failed(sessions, info)
        raise


async def claim(session: AsyncSession, tool: Tool, args: Json, info: CallInfo) -> None:
    await session.execute(
        insert(ToolCall)
        .values(
            run_id=info.run_id,
            step_id=info.step_id,
            tool_name=tool.name,
            idempotency_key=info.idempotency_key,
            request=args,
            attempts=1,
        )
        .on_conflict_do_update(
            index_elements=[ToolCall.idempotency_key],
            set_={
                "status": "started",
                "attempts": ToolCall.attempts + 1,
                "updated_at": func.now(),
            },
            where=ToolCall.status != "succeeded",
        )
    )


async def mark_failed(sessions: SessionFactory, info: CallInfo) -> None:
    try:
        async with sessions() as session, session.begin():
            await session.execute(
                update(ToolCall)
                .where(
                    ToolCall.idempotency_key == info.idempotency_key,
                    ToolCall.status == "started",
                )
                .values(status="failed")
            )
    except Exception:
        log.warning("couldn't mark tool call %s failed", info.idempotency_key, exc_info=True)
