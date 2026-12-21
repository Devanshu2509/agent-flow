import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from engine import events
from engine.db import Run
from engine.db import Workflow as WorkflowRow
from engine.events import EventType, Json, NewEvent
from engine.outbox import STEPS_STREAM, enqueue

if TYPE_CHECKING:
    from engine.workflow import Workflow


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


async def start_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    input: Json,
    first_step: str,
    workflow: str | None = None,
) -> None:
    created: Json = {"input": input}
    if workflow:
        created["workflow"] = workflow
    await events.append(
        session,
        run_id,
        0,
        [
            NewEvent(EventType.RUN_CREATED, created),
            schedule_step(session, run_id, first_step),
        ],
    )
    await session.execute(update(Run).where(Run.id == run_id).values(current_step=first_step))


async def create_run(
    session: AsyncSession, workflow: "Workflow", input: Json, tenant_id: str = "default"
) -> uuid.UUID:
    workflow_id = await session.scalar(
        pg_insert(WorkflowRow)
        .values(
            tenant_id=tenant_id,
            name=workflow.name,
            version=workflow.version,
            definition=workflow.definition(),
        )
        .on_conflict_do_update(
            constraint="uq_workflows_tenant_id_name_version",
            set_={"definition": workflow.definition()},
        )
        .returning(WorkflowRow.id)
    )
    run = Run(tenant_id=tenant_id, workflow_id=workflow_id, input=input)
    session.add(run)
    await session.flush()
    await start_run(session, run.id, input, workflow.first_step, workflow.name)
    return run.id
