import uuid
from typing import Literal

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from engine import events
from engine.db import Approval, Run
from engine.events import EventType, NewEvent
from engine.runs import schedule_step
from engine.state import replay
from engine.workflow import Pause

Verdict = Literal["approved", "rejected"]


class ApprovalNotFound(Exception):
    pass


class ApprovalClosed(Exception):
    """Someone else decided first, or nobody did in time."""

    def __init__(self, status: str) -> None:
        super().__init__(f"this approval is already {status}")
        self.status = status


async def request(
    session: AsyncSession, run_id: uuid.UUID, step_id: str, question: Pause
) -> NewEvent:
    expires_at = func.now() + question.expires_after if question.expires_after else None
    row = await session.execute(
        insert(Approval)
        .values(
            run_id=run_id,
            step_id=step_id,
            prompt=question.prompt,
            context=question.context,
            expires_at=expires_at,
        )
        .returning(Approval.id, Approval.expires_at)
    )
    approval_id, deadline = row.one()
    return NewEvent(
        EventType.APPROVAL_REQUESTED,
        {
            "step_id": step_id,
            "approval_id": str(approval_id),
            "prompt": question.prompt,
            "context": question.context,
            "question_hash": question.hash,
            "expires_at": deadline.isoformat() if deadline else None,
        },
    )


async def decide(
    session: AsyncSession,
    approval_id: uuid.UUID,
    tenant_id: str,
    verdict: Verdict,
    by: str,
    comment: str | None = None,
) -> Approval:
    found = (
        await session.execute(
            select(Approval, func.coalesce(Approval.expires_at <= func.now(), False))
            .join(Run, Run.id == Approval.run_id)
            .where(Approval.id == approval_id, Run.tenant_id == tenant_id)
            .with_for_update(of=Approval)
        )
    ).first()
    if found is None:
        raise ApprovalNotFound(approval_id)
    approval, overdue = found
    if approval.status == verdict:
        # A double click, or a retry after a lost response.
        return approval
    if approval.status != "pending":
        raise ApprovalClosed(approval.status)
    if overdue:
        # The reaper just hasn't got to it yet.
        raise ApprovalClosed("expired")
    await settle(session, approval, verdict, by, comment)
    return approval


async def expire_overdue(session: AsyncSession, limit: int = 100) -> list[uuid.UUID]:
    overdue = (
        await session.scalars(
            select(Approval)
            .join(Run, Run.id == Approval.run_id)
            .where(
                Approval.status == "pending",
                Approval.expires_at <= func.now(),
                Run.status == "waiting",
            )
            .order_by(Approval.expires_at)
            .limit(limit)
            .with_for_update(of=Approval, skip_locked=True)
        )
    ).all()
    for approval in overdue:
        await settle(session, approval, "expired")
    return [approval.run_id for approval in overdue]


async def settle(
    session: AsyncSession,
    approval: Approval,
    status: str,
    by: str | None = None,
    comment: str | None = None,
) -> None:
    """Saves the decision and schedules the waiting step again, in the caller's transaction."""
    waiting = await session.execute(
        update(Run)
        .where(Run.id == approval.run_id, Run.status == "waiting")
        .values(status="running", version=Run.version + 1)
        .returning(Run.id)
    )
    if waiting.first() is None:
        raise ApprovalClosed("closed, because its run is no longer waiting")

    state = replay(approval.run_id, await events.load(session, approval.run_id))
    decided = NewEvent(
        EventType.APPROVAL_DECIDED,
        {
            "step_id": approval.step_id,
            "approval_id": str(approval.id),
            "status": status,
            "by": by,
            "comment": comment,
        },
    )
    again = schedule_step(session, approval.run_id, approval.step_id, state.attempt)
    await events.append(session, approval.run_id, state.last_seq, [decided, again])

    approval.status = status
    approval.decided_by = by
    approval.comment = comment
    approval.decided_at = await session.scalar(select(func.now()))
    await session.flush()


async def inbox(
    session: AsyncSession, tenant_id: str, status: str = "pending", limit: int = 50
) -> list[Approval]:
    query = (
        select(Approval)
        .join(Run, Run.id == Approval.run_id)
        .where(Run.tenant_id == tenant_id, Approval.status == status)
        .order_by(Approval.created_at, Approval.id)
        .limit(limit)
    )
    if status == "pending":
        # An overdue one can't be decided any more, even if the reaper hasn't marked it yet.
        # Neither can one whose run was cancelled.
        query = query.where(
            Run.status == "waiting",
            or_(Approval.expires_at.is_(None), Approval.expires_at > func.now()),
        )
    return list(await session.scalars(query))
