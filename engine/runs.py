import uuid
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from engine import events
from engine.db import Run
from engine.events import EventType, Json, NewEvent
from engine.outbox import STEPS_STREAM, enqueue


def schedule_step(
    session: AsyncSession,
    run_id: uuid.UUID,
    step_id: str,
    attempt: int = 1,
    delay: timedelta | None = None,
) -> NewEvent:
    message = {"run_id": str(run_id), "step_id": step_id, "attempt": attempt}
    enqueue(session, STEPS_STREAM, message, delay)
    payload: Json = {"step_id": step_id, "attempt": attempt}
    if delay:
        payload["delay_seconds"] = round(delay.total_seconds(), 3)
    return NewEvent(EventType.STEP_SCHEDULED, payload)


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
    await session.execute(update(Run).where(Run.id == run_id).values(current_step=first_step))
