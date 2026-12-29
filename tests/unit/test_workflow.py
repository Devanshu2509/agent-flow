import contextlib
import uuid
from datetime import UTC, datetime

import pytest

from engine.events import EventType, Json, NewEvent, RecordedEvent
from engine.retries import PermanentError
from engine.state import ReplayError, RunState
from engine.workflow import (
    NonDeterminismError,
    Pause,
    Registry,
    RunLLM,
    RunTool,
    StepContext,
    StepResult,
    UnknownStep,
    Workflow,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def started_run() -> RunState:
    state = RunState(run_id=uuid.uuid4())
    opening: list[tuple[EventType, Json]] = [
        (EventType.RUN_CREATED, {"input": {}, "workflow": "demo"}),
        (EventType.STEP_SCHEDULED, {"step_id": "a", "attempt": 1}),
        (EventType.STEP_STARTED, {"step_id": "a", "attempt": 1}),
    ]
    for type, payload in opening:
        apply(state, type, payload)
    return state


def apply(state: RunState, type: EventType, payload: Json) -> None:
    state.apply(RecordedEvent(state.run_id, state.last_seq + 1, type, payload, NOW))


class ToolLog:
    def __init__(self, fail: bool = False) -> None:
        self.keys: list[str] = []
        self.fail = fail

    async def __call__(self, name: str, args: Json, idempotency_key: str) -> Json:
        self.keys.append(idempotency_key)
        if self.fail:
            raise ConnectionError("mail server down")
        return {"sent_to": args["to"]}


async def no_llm(request: Json) -> Json:
    raise AssertionError("no model in this test")


def context(state: RunState, tool: RunTool | None = None, llm: RunLLM = no_llm) -> StepContext:
    async def record(new_events: list[NewEvent]) -> None:
        for event in new_events:
            apply(state, event.type, event.payload)

    return StepContext(state, "a", record, tool or ToolLog(), llm)


async def test_now_and_uuid_are_the_same_on_rerun() -> None:
    state = started_run()
    first = context(state)
    first_values = (await first.now(), await first.uuid())

    second = context(state)
    assert (await second.now(), await second.uuid()) == first_values
    assert state.last_seq == 5


async def test_finished_tool_call_is_not_repeated() -> None:
    state = started_run()
    tool = ToolLog()
    assert await context(state, tool).call_tool("send_email", {"to": "a@x.io"}) == {
        "sent_to": "a@x.io"
    }

    again = await context(state, tool).call_tool("send_email", {"to": "a@x.io"})

    assert again == {"sent_to": "a@x.io"}
    assert len(tool.keys) == 1


async def test_unfinished_tool_call_is_retried_with_the_same_key() -> None:
    state = started_run()
    broken = ToolLog(fail=True)
    with pytest.raises(ConnectionError):
        await context(state, broken).call_tool("send_email", {"to": "a@x.io"})

    working = ToolLog()
    await context(state, working).call_tool("send_email", {"to": "a@x.io"})

    assert broken.keys == working.keys
    types = [record.kind for record in state.step_records["a"]]
    assert types == ["tool"]


async def test_changing_the_order_of_calls_is_caught() -> None:
    state = started_run()
    await context(state).uuid()

    with pytest.raises(NonDeterminismError):
        await context(state).now()


@pytest.mark.parametrize("fail", [False, True])
async def test_changing_tool_arguments_on_rerun_is_caught(fail: bool) -> None:
    state = started_run()
    with contextlib.suppress(ConnectionError):
        await context(state, ToolLog(fail)).call_tool("send_email", {"to": "a@x.io"})

    rerun = ToolLog()
    with pytest.raises(NonDeterminismError, match="different arguments"):
        await context(state, rerun).call_tool("send_email", {"to": "b@x.io"})
    assert rerun.keys == []


async def test_records_are_cleared_when_the_step_completes() -> None:
    state = started_run()
    await context(state).uuid()
    apply(state, EventType.STEP_COMPLETED, {"step_id": "a", "output": {}})

    assert "a" not in state.step_records


def test_tool_result_without_a_call_is_rejected() -> None:
    state = started_run()

    with pytest.raises(ReplayError):
        apply(state, EventType.TOOL_RESULT, {"step_id": "a", "tool": "x", "result": {}})


async def noop(ctx: StepContext) -> StepResult:
    return StepResult()


def test_first_registered_step_is_the_entry_point() -> None:
    flow = Workflow("demo")
    flow.step("receive")(noop)
    flow.step("reply")(noop)

    assert flow.first_step == "receive"
    assert flow.definition() == {"first_step": "receive", "steps": ["receive", "reply"]}
    with pytest.raises(ValueError, match="twice"):
        flow.step("reply")(noop)


def test_unknown_workflows_and_steps_are_permanent_failures() -> None:
    flow = Workflow("demo")
    flow.step("receive")(noop)
    registry = Registry(flow)

    assert registry.step("demo", "receive").fn is noop
    for workflow, step_id in [("other", "receive"), ("demo", "missing"), (None, "receive")]:
        with pytest.raises(UnknownStep) as error:
            registry.step(workflow, step_id)
        assert isinstance(error.value, PermanentError)


def answer(state: RunState, question: Pause, status: str) -> None:
    asked = {"step_id": "a", "question_hash": question.hash}
    apply(state, EventType.APPROVAL_REQUESTED, asked)
    decided = {"step_id": "a", "status": status, "by": "Asha", "comment": None}
    apply(state, EventType.APPROVAL_DECIDED, decided)


async def test_question_pauses_even_a_step_that_catches_every_exception() -> None:
    async def careless(ctx: StepContext) -> None:
        with contextlib.suppress(Exception):
            await ctx.ask_person("Send it?", {"reply": "Hello"})

    with pytest.raises(Pause, match="Send it"):
        await careless(context(started_run()))


async def test_decision_only_counts_for_the_question_it_answered() -> None:
    state = started_run()
    with pytest.raises(Pause) as paused:
        await context(state).ask_person("Send it?", {"reply": "Hello"})
    answer(state, paused.value, "approved")

    assert (await context(state).ask_person("Send it?", {"reply": "Hello"})).approved
    with pytest.raises(NonDeterminismError):
        await context(state).ask_person("Send it?", {"reply": "Something else"})


async def test_only_approved_counts_as_a_yes() -> None:
    for status in ("rejected", "expired"):
        state = started_run()
        answer(state, Pause("Send it?", {}, None), status)
        assert not (await context(state).ask_person("Send it?", {})).approved


async def test_step_can_ask_only_once() -> None:
    state = started_run()
    answer(state, Pause("First?", {}, None), "approved")
    ctx = context(state)
    await ctx.ask_person("First?", {})
    with pytest.raises(PermanentError, match="only ask a person once"):
        await ctx.ask_person("Second?", {})


def test_decision_without_a_question_is_rejected() -> None:
    with pytest.raises(ReplayError, match="answers no question"):
        apply(started_run(), EventType.APPROVAL_DECIDED, {"step_id": "a"})
