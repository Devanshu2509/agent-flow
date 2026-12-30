from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from engine.events import EventType, Json, RecordedEvent

StepStatus = Literal["scheduled", "running", "waiting", "completed", "failed", "cancelled"]


@dataclass
class StepSummary:
    id: str
    status: StepStatus = "scheduled"
    attempt: int = 1
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    output: Json | None = None


@dataclass
class Timeline:
    steps: list[StepSummary] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    # None once a call has no known price.
    cost_usd: float | None = 0


def timeline(events: Iterable[RecordedEvent]) -> Timeline:
    """What a person wants to see of a run, worked out from its log."""
    result = Timeline()
    steps: dict[str, StepSummary] = {}
    latest: StepSummary | None = None
    for event in events:
        payload = event.payload
        if "step_id" in payload:
            latest = steps.setdefault(payload["step_id"], StepSummary(payload["step_id"]))
        if latest is None:
            continue
        match event.type:
            case EventType.STEP_SCHEDULED:
                latest.status = "scheduled"
                latest.attempt = payload.get("attempt", 1)
                latest.finished_at = None
            case EventType.STEP_STARTED:
                latest.status = "running"
                latest.started_at = latest.started_at or event.created_at
            case EventType.LLM_CALLED:
                result.tokens_in += payload.get("tokens_in", 0)
                result.tokens_out += payload.get("tokens_out", 0)
                cost = payload.get("cost_usd")
                if cost is None or result.cost_usd is None:
                    result.cost_usd = None
                else:
                    result.cost_usd = round(result.cost_usd + cost, 6)
            case EventType.APPROVAL_REQUESTED:
                latest.status = "waiting"
            case EventType.STEP_COMPLETED:
                latest.status = "completed"
                latest.finished_at = event.created_at
                latest.output = payload.get("output", {})
                latest.error = None
            case EventType.STEP_FAILED:
                latest.status = "failed"
                latest.finished_at = event.created_at
                latest.error = payload.get("error")
            case EventType.RUN_CANCELLED:
                latest.status = "cancelled"
                latest.finished_at = event.created_at
    result.steps = list(steps.values())
    return result
