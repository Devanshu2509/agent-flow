import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from engine import events
from engine.events import EventType, Json, NewEvent
from engine.outbox import STEPS_STREAM, enqueue


def schedule_step(session: AsyncSession, run_id: uuid.UUID, step_id: str) -> NewEvent:
    enqueue(session, STEPS_STREAM, {"run_id": str(run_id), "step_id": step_id})
    return NewEvent(EventType.STEP_SCHEDULED, {"step_id": step_id, "attempt": 1})


async def start_run(session: AsyncSession, run_id: uuid.UUID, input: Json, first_step: str) -> None:
    await events.append(
        session,
        run_id,
        0,
        [
            NewEvent(EventType.RUN_CREATED, {"input": input}),
            schedule_step(session, run_id, first_step),
        ],
    )
