import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import Event

Json = dict[str, Any]

SEQ_CONSTRAINT = "uq_events_run_id_seq"


class EventType(StrEnum):
    RUN_CREATED = "RunCreated"
    STEP_SCHEDULED = "StepScheduled"
    STEP_STARTED = "StepStarted"
    LLM_CALLED = "LLMCalled"
    MARKER_RECORDED = "MarkerRecorded"
    TOOL_CALLED = "ToolCalled"
    TOOL_RESULT = "ToolResult"
    APPROVAL_REQUESTED = "ApprovalRequested"
    APPROVAL_DECIDED = "ApprovalDecided"
    STEP_COMPLETED = "StepCompleted"
    STEP_FAILED = "StepFailed"
    RUN_COMPLETED = "RunCompleted"
    RUN_FAILED = "RunFailed"
    RUN_CANCELLED = "RunCancelled"
    RUN_RESUMED = "RunResumed"


@dataclass(frozen=True)
class NewEvent:
    type: EventType
    payload: Json = field(default_factory=dict)


@dataclass(frozen=True)
class RecordedEvent:
    run_id: uuid.UUID
    seq: int
    type: EventType
    payload: Json
    created_at: datetime


class ConcurrencyError(Exception):
    def __init__(self, run_id: uuid.UUID, expected_seq: int) -> None:
        super().__init__(f"run {run_id} moved past seq {expected_seq} before this append")
        self.run_id = run_id
        self.expected_seq = expected_seq


async def append(
    session: AsyncSession,
    run_id: uuid.UUID,
    expected_seq: int,
    events: Sequence[NewEvent],
) -> list[RecordedEvent]:
    if expected_seq < 0:
        raise ValueError("expected_seq can't be negative")
    if not events:
        raise ValueError("nothing to append")

    rows = [
        {
            "run_id": run_id,
            "seq": expected_seq + offset,
            "type": event.type,
            "payload": event.payload,
        }
        for offset, event in enumerate(events, start=1)
    ]
    statement = insert(Event).returning(
        Event.run_id, Event.seq, Event.type, Event.payload, Event.created_at
    )
    try:
        async with session.begin_nested():
            result = await session.execute(statement, rows)
    except IntegrityError as error:
        if SEQ_CONSTRAINT in str(error.orig):
            raise ConcurrencyError(run_id, expected_seq) from error
        raise

    recorded = [to_recorded(*row) for row in result.all()]
    return sorted(recorded, key=lambda event: event.seq)


async def load(session: AsyncSession, run_id: uuid.UUID, after_seq: int = 0) -> list[RecordedEvent]:
    result = await session.execute(
        select(Event.run_id, Event.seq, Event.type, Event.payload, Event.created_at)
        .where(Event.run_id == run_id, Event.seq > after_seq)
        .order_by(Event.seq)
    )
    return [to_recorded(*row) for row in result.all()]


async def last_seq(session: AsyncSession, run_id: uuid.UUID) -> int:
    result = await session.scalar(
        select(func.coalesce(func.max(Event.seq), 0)).where(Event.run_id == run_id)
    )
    return int(result or 0)


def to_recorded(
    run_id: uuid.UUID, seq: int, type: str, payload: Json, created_at: datetime
) -> RecordedEvent:
    return RecordedEvent(
        run_id=run_id, seq=seq, type=EventType(type), payload=payload, created_at=created_at
    )
