import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from engine.events import EventType, Json, RecordedEvent

RunStatus = Literal["pending", "running", "waiting", "completed", "failed", "cancelled"]
TERMINAL: frozenset[RunStatus] = frozenset({"completed", "failed", "cancelled"})


class ReplayError(Exception):
    pass


@dataclass
class Recorded:
    kind: str
    name: str = ""
    value: Any = None
    key: str = ""
    done: bool = True
    error: str | None = None


@dataclass
class RunState:
    run_id: uuid.UUID
    workflow: str | None = None
    status: RunStatus = "pending"
    input: Json = field(default_factory=dict)
    output: Json | None = None
    error: str | None = None
    current_step: str | None = None
    attempt: int = 0
    step_outputs: dict[str, Json] = field(default_factory=dict)
    step_records: dict[str, list[Recorded]] = field(default_factory=dict)
    asked: set[str] = field(default_factory=set)
    last_seq: int = 0

    @property
    def finished(self) -> bool:
        return self.status in TERMINAL

    def apply(self, event: RecordedEvent) -> None:
        if event.run_id != self.run_id:
            raise ReplayError(f"event for run {event.run_id} applied to run {self.run_id}")
        if event.seq != self.last_seq + 1:
            raise ReplayError(f"expected seq {self.last_seq + 1}, got {event.seq}")
        if event.type == EventType.RUN_RESUMED:
            if self.status != "failed":
                raise ReplayError(f"RunResumed on a run that is {self.status}")
        elif self.finished:
            raise ReplayError(f"{event.type} after run already {self.status}")
        if (event.type == EventType.RUN_CREATED) != (event.seq == 1):
            raise ReplayError("RunCreated must be the first event, and only the first")

        payload = event.payload
        match event.type:
            case EventType.RUN_CREATED:
                self.input = payload.get("input", {})
                self.workflow = payload.get("workflow")
            case EventType.STEP_SCHEDULED:
                self.current_step = payload["step_id"]
                self.attempt = payload.get("attempt", 1)
            case EventType.STEP_STARTED:
                self.status = "running"
            case EventType.APPROVAL_REQUESTED:
                self.status = "waiting"
                self.asked.add(payload["step_id"])
                self.records(payload).append(
                    Recorded("question", key=payload.get("question_hash", ""), done=False)
                )
            case EventType.APPROVAL_DECIDED:
                records = self.records(payload)
                if not records or records[-1].kind != "question" or records[-1].done:
                    raise ReplayError(f"ApprovalDecided at seq {event.seq} answers no question")
                self.status = "running"
                records[-1].value = payload
                records[-1].done = True
            case EventType.STEP_COMPLETED:
                self.step_outputs[payload["step_id"]] = payload.get("output", {})
                self.step_records.pop(payload["step_id"], None)
            case EventType.MARKER_RECORDED:
                self.records(payload).append(Recorded(payload["kind"], value=payload["value"]))
            case EventType.TOOL_CALLED:
                self.records(payload).append(
                    Recorded("tool", payload["tool"], key=payload["idempotency_key"], done=False)
                )
            case EventType.TOOL_RESULT:
                records = self.records(payload)
                if not records or records[-1].kind != "tool" or records[-1].done:
                    raise ReplayError(f"ToolResult at seq {event.seq} has no open ToolCalled")
                records[-1].value = payload.get("result")
                records[-1].error = payload.get("error")
                records[-1].done = True
            case EventType.STEP_FAILED:
                self.error = payload.get("error")
            case EventType.RUN_COMPLETED:
                self.status = "completed"
                self.output = payload.get("output", {})
                self.current_step = None
            case EventType.RUN_FAILED:
                self.status = "failed"
                self.error = payload.get("error")
            case EventType.RUN_CANCELLED:
                self.status = "cancelled"
            case EventType.RUN_RESUMED:
                self.status = "running"
                self.error = None
                self.reopen_failed_call()
            case EventType.LLM_CALLED:
                self.records(payload).append(
                    Recorded("llm", value=payload, key=payload["prompt_hash"])
                )

        self.last_seq = event.seq

    def reopen_failed_call(self) -> None:
        """Lets a tool call that ended the run be made again, under the same idempotency key."""
        records = self.step_records.get(self.current_step or "", [])
        if records and records[-1].error is not None:
            records[-1].error = None
            records[-1].done = False

    def records(self, payload: Json) -> list[Recorded]:
        return self.step_records.setdefault(payload["step_id"], [])


def replay(run_id: uuid.UUID, events: Iterable[RecordedEvent]) -> RunState:
    state = RunState(run_id=run_id)
    for event in events:
        state.apply(event)
    return state
