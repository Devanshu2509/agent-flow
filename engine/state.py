import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from engine.events import EventType, Json, RecordedEvent

RunStatus = Literal["pending", "running", "waiting", "completed", "failed", "cancelled"]
TERMINAL: frozenset[RunStatus] = frozenset({"completed", "failed", "cancelled"})


class ReplayError(Exception):
    pass


@dataclass
class RunState:
    run_id: uuid.UUID
    status: RunStatus = "pending"
    input: Json = field(default_factory=dict)
    output: Json | None = None
    error: str | None = None
    current_step: str | None = None
    attempt: int = 0
    step_outputs: dict[str, Json] = field(default_factory=dict)
    last_seq: int = 0

    @property
    def finished(self) -> bool:
        return self.status in TERMINAL

    def apply(self, event: RecordedEvent) -> None:
        if event.run_id != self.run_id:
            raise ReplayError(f"event for run {event.run_id} applied to run {self.run_id}")
        if event.seq != self.last_seq + 1:
            raise ReplayError(f"expected seq {self.last_seq + 1}, got {event.seq}")
        if self.finished:
            raise ReplayError(f"{event.type} after run already {self.status}")
        if (event.type == EventType.RUN_CREATED) != (event.seq == 1):
            raise ReplayError("RunCreated must be the first event, and only the first")

        payload = event.payload
        match event.type:
            case EventType.RUN_CREATED:
                self.input = payload.get("input", {})
            case EventType.STEP_SCHEDULED:
                self.current_step = payload["step_id"]
                self.attempt = payload.get("attempt", 1)
            case EventType.STEP_STARTED:
                self.status = "running"
            case EventType.APPROVAL_REQUESTED:
                self.status = "waiting"
            case EventType.APPROVAL_DECIDED:
                self.status = "running"
            case EventType.STEP_COMPLETED:
                self.step_outputs[payload["step_id"]] = payload.get("output", {})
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
            case EventType.LLM_CALLED | EventType.TOOL_CALLED | EventType.TOOL_RESULT:
                pass

        self.last_seq = event.seq


def replay(run_id: uuid.UUID, events: Iterable[RecordedEvent]) -> RunState:
    state = RunState(run_id=run_id)
    for event in events:
        state.apply(event)
    return state
