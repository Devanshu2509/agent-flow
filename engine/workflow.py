import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from engine.events import EventType, Json, NewEvent
from engine.retries import PermanentError, RetryPolicy
from engine.state import Recorded, RunState
from engine.tools import ToolError


class NonDeterminismError(PermanentError):
    pass


class UnknownStep(PermanentError):
    pass


@dataclass(frozen=True)
class StepResult:
    output: Json = field(default_factory=dict)
    next_step: str | None = None


RunTool = Callable[[str, Json, str], Awaitable[Json]]
RunLLM = Callable[[Json], Awaitable[Json]]
Record = Callable[[list[NewEvent]], Awaitable[None]]


class StepContext:
    def __init__(
        self,
        state: RunState,
        step_id: str,
        record: Record,
        run_tool: RunTool,
        run_llm: RunLLM,
    ) -> None:
        self.state = state
        self.step_id = step_id
        self.record = record
        self.run_tool = run_tool
        self.run_llm = run_llm
        self.position = 0

    @property
    def run_id(self) -> uuid.UUID:
        return self.state.run_id

    @property
    def attempt(self) -> int:
        return self.state.attempt

    @property
    def input(self) -> Json:
        return self.state.input

    @property
    def outputs(self) -> dict[str, Json]:
        return self.state.step_outputs

    async def now(self) -> datetime:
        value = await self.remember("now", lambda: datetime.now(UTC).isoformat())
        return datetime.fromisoformat(value)

    async def uuid(self) -> uuid.UUID:
        value = await self.remember("uuid", lambda: str(uuid.uuid4()))
        return uuid.UUID(value)

    async def call_tool(self, name: str, args: Json) -> Json:
        position, recorded = self.next_record("tool", name)
        key = idempotency_key(self.run_id, self.step_id, position, name, args)
        if recorded and recorded.key != key:
            raise NonDeterminismError(
                f"step {self.step_id} call #{position + 1} to {name} has different arguments"
                " than when first run"
            )
        if recorded and recorded.done:
            if recorded.error is not None:
                raise ToolError(recorded.error)
            result: Json = recorded.value
            return result

        if not recorded:
            called = {"step_id": self.step_id, "tool": name, "args": args, "idempotency_key": key}
            await self.record([NewEvent(EventType.TOOL_CALLED, called)])

        finished: Json = {"step_id": self.step_id, "tool": name}
        try:
            result = await self.run_tool(name, args, key)
        except ToolError as error:
            finished["error"] = str(error)
            await self.record([NewEvent(EventType.TOOL_RESULT, finished)])
            raise
        finished["result"] = result
        await self.record([NewEvent(EventType.TOOL_RESULT, finished)])
        return result

    async def call_llm(self, request: Json) -> Json:
        prompt_hash = digest(request)
        position, recorded = self.next_record("llm", "")
        if recorded:
            if recorded.key != prompt_hash:
                raise NonDeterminismError(
                    f"step {self.step_id} call #{position + 1} sends a different prompt"
                    " than when first run"
                )
            replayed: Json = recorded.value
            return replayed

        reply = await self.run_llm(request)
        called = {**reply, "step_id": self.step_id, "prompt_hash": prompt_hash}
        await self.record([NewEvent(EventType.LLM_CALLED, called)])
        return reply

    async def remember(self, kind: str, compute: Callable[[], str]) -> str:
        _, recorded = self.next_record(kind, "")
        if recorded:
            value: str = recorded.value
            return value
        value = compute()
        await self.record(
            [
                NewEvent(
                    EventType.MARKER_RECORDED,
                    {"step_id": self.step_id, "kind": kind, "value": value},
                )
            ]
        )
        return value

    def next_record(self, kind: str, name: str) -> tuple[int, Recorded | None]:
        position = self.position
        self.position += 1
        records = self.state.step_records.get(self.step_id, [])
        if position >= len(records):
            return position, None
        recorded = records[position]
        if recorded.kind != kind or recorded.name != name:
            raise NonDeterminismError(
                f"step {self.step_id} call #{position + 1} was {recorded.kind} {recorded.name}"
                f" when first run, now {kind} {name}"
            )
        return position, recorded


def idempotency_key(run_id: uuid.UUID, step_id: str, position: int, tool: str, args: Json) -> str:
    return digest([str(run_id), step_id, position, tool, args])


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


StepFn = Callable[[StepContext], Awaitable[StepResult]]


@dataclass(frozen=True)
class Step:
    fn: StepFn
    retry: RetryPolicy | None = None
    timeout_seconds: float | None = None


class StepSource(Protocol):
    def step(self, workflow: str | None, step_id: str) -> Step: ...


class Workflow:
    def __init__(self, name: str, version: int = 1) -> None:
        self.name = name
        self.version = version
        self.steps: dict[str, Step] = {}

    @property
    def first_step(self) -> str:
        if not self.steps:
            raise ValueError(f"workflow {self.name} has no steps")
        return next(iter(self.steps))

    def step(
        self,
        step_id: str,
        *,
        retry: RetryPolicy | None = None,
        timeout_seconds: float | None = None,
    ) -> Callable[[StepFn], StepFn]:
        def register(fn: StepFn) -> StepFn:
            if step_id in self.steps:
                raise ValueError(f"step {step_id} registered twice in {self.name}")
            self.steps[step_id] = Step(fn, retry, timeout_seconds)
            return fn

        return register

    def definition(self) -> Json:
        return {"first_step": self.first_step, "steps": list(self.steps)}


class Registry:
    def __init__(self, *workflows: Workflow) -> None:
        self.workflows = {workflow.name: workflow for workflow in workflows}

    def step(self, workflow: str | None, step_id: str) -> Step:
        found = self.workflows.get(workflow or "")
        if found is None:
            raise UnknownStep(f"no workflow named {workflow!r}")
        if step_id not in found.steps:
            raise UnknownStep(f"workflow {workflow} has no step {step_id!r}")
        return found.steps[step_id]
