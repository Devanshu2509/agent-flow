import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from engine import events
from engine.db import Run
from engine.db import Workflow as WorkflowRow
from engine.events import EventType, Json, NewEvent
from engine.outbox import STEPS_STREAM, enqueue
from engine.state import RunState, replay

if TYPE_CHECKING:
    from engine.workflow import Workflow


class RunNotFound(Exception):
    pass


class RunConflict(Exception):
    """The run isn't in a state that allows this."""


class KeyReused(Exception):
    """The idempotency key already belongs to a different request."""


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
    run_id, _ = await create_run_once(session, workflow, input, tenant_id, None)
    return run_id


async def create_run_once(
    session: AsyncSession, workflow: "Workflow", input: Json, tenant_id: str, key: str | None
) -> tuple[uuid.UUID, bool]:
    """Returns the run and whether it is new. The same key gives the same run back."""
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
    # With two requests at once, the second waits for the first and then finds its run below.
    run_id = await session.scalar(
        pg_insert(Run)
        .values(tenant_id=tenant_id, workflow_id=workflow_id, input=input, idempotency_key=key)
        .on_conflict_do_nothing(constraint="uq_runs_tenant_id_idempotency_key")
        .returning(Run.id)
    )
    if run_id:
        await start_run(session, run_id, input, workflow.first_step, workflow.name)
        return run_id, True

    earlier = await session.execute(
        select(Run.id, Run.input, WorkflowRow.name)
        .join(WorkflowRow, WorkflowRow.id == Run.workflow_id)
        .where(Run.tenant_id == tenant_id, Run.idempotency_key == key)
    )
    earlier_id, earlier_input, earlier_workflow = earlier.one()
    if (earlier_workflow, earlier_input) != (workflow.name, input):
        raise KeyReused("this Idempotency-Key was already used for a different request")
    return earlier_id, False


async def find_run(
    session: AsyncSession, run_id: uuid.UUID, tenant_id: str
) -> tuple[Run, WorkflowRow]:
    found = await session.execute(
        select(Run, WorkflowRow)
        .join(WorkflowRow, WorkflowRow.id == Run.workflow_id)
        .where(Run.id == run_id, Run.tenant_id == tenant_id)
    )
    row = found.one_or_none()
    if row is None:
        raise RunNotFound(run_id)
    return row[0], row[1]


async def list_runs(
    session: AsyncSession,
    tenant_id: str,
    *,
    status: str | None = None,
    workflow: str | None = None,
    after: tuple[datetime, uuid.UUID] | None = None,
    limit: int = 20,
) -> list[tuple[Run, WorkflowRow]]:
    """Newest first. `after` is the created_at and id of the last run already seen."""
    query = (
        select(Run, WorkflowRow)
        .join(WorkflowRow, WorkflowRow.id == Run.workflow_id)
        .where(Run.tenant_id == tenant_id)
        .order_by(Run.created_at.desc(), Run.id)
        .limit(limit)
    )
    if status:
        query = query.where(Run.status == status)
    if workflow:
        query = query.where(WorkflowRow.name == workflow)
    if after:
        created_at, run_id = after
        # The first condition lets the index jump to the right place, the second is exact.
        query = query.where(
            Run.created_at <= created_at,
            or_(Run.created_at < created_at, Run.id > run_id),
        )
    return [(run, its_workflow) for run, its_workflow in await session.execute(query)]


async def lock_run(
    session: AsyncSession, run_id: uuid.UUID, tenant_id: str
) -> tuple[Run, RunState]:
    """Nobody can add events to the run until the caller's transaction ends."""
    run = await session.scalar(
        select(Run).where(Run.id == run_id, Run.tenant_id == tenant_id).with_for_update()
    )
    if run is None:
        raise RunNotFound(run_id)
    return run, replay(run_id, await events.load(session, run_id))


async def cancel_run(session: AsyncSession, run_id: uuid.UUID, tenant_id: str) -> None:
    run, state = await lock_run(session, run_id, tenant_id)
    if state.status == "cancelled":
        return
    if state.finished:
        raise RunConflict(f"this run is already {state.status}")
    await events.append(session, run_id, state.last_seq, [NewEvent(EventType.RUN_CANCELLED)])
    run.status = "cancelled"
    run.version += 1
    # Without the lease, whoever was working on it can't save anything from here on.
    run.lease_owner = None
    run.lease_expires_at = None
    await session.flush()


async def resume_run(session: AsyncSession, run_id: uuid.UUID, tenant_id: str) -> None:
    """Gives the failed step a fresh set of attempts. Everything recorded so far is kept."""
    run, state = await lock_run(session, run_id, tenant_id)
    if state.status != "failed" or state.current_step is None:
        raise RunConflict(f"only a failed run can be replayed, and this one is {state.status}")
    again = schedule_step(session, run_id, state.current_step)
    await events.append(session, run_id, state.last_seq, [NewEvent(EventType.RUN_RESUMED), again])
    run.status = "running"
    run.version += 1
    await session.flush()
