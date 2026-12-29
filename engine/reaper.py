import asyncio
import contextlib
import logging
import uuid
from datetime import timedelta

from sqlalchemy import Text, and_, cast, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from engine import events
from engine.approvals import expire_overdue
from engine.config import get_settings
from engine.connections import SessionFactory, create_db_engine, create_session_factory
from engine.db import OutboxMessage, Run
from engine.db.models import ACTIVE_RUN_STATUSES
from engine.outbox import STEPS_STREAM, enqueue
from engine.relay import wait_or_stop
from engine.state import replay

log = logging.getLogger(__name__)


async def requeue_stuck_runs(
    session: AsyncSession, stuck_after: timedelta, limit: int = 100
) -> list[uuid.UUID]:
    queued = (
        select(OutboxMessage.id)
        .where(
            OutboxMessage.published_at.is_(None),
            OutboxMessage.payload["run_id"].astext == cast(Run.id, Text),
        )
        .exists()
    )
    lease_expired = Run.lease_expires_at < func.now()
    forgotten = and_(
        Run.lease_owner.is_(None),
        Run.updated_at < func.now() - stuck_after,
        ~queued,
    )
    run_ids = list(
        (
            await session.scalars(
                select(Run.id)
                .where(
                    Run.status.in_(ACTIVE_RUN_STATUSES),
                    Run.current_step.is_not(None),
                    or_(lease_expired, forgotten),
                )
                .order_by(Run.updated_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
    )

    for run_id in run_ids:
        state = replay(run_id, await events.load(session, run_id))
        if state.finished or state.current_step is None:
            continue
        message = {"run_id": str(run_id), "step_id": state.current_step, "attempt": state.attempt}
        enqueue(session, STEPS_STREAM, message)

    if run_ids:
        await session.execute(
            update(Run)
            .where(Run.id.in_(run_ids))
            .values(lease_owner=None, lease_expires_at=None, updated_at=func.now())
        )
    return run_ids


async def run_reaper(
    sessions: SessionFactory,
    stop: asyncio.Event,
    *,
    interval_seconds: float = 15.0,
    stuck_after: timedelta = timedelta(minutes=5),
) -> None:
    while not stop.is_set():
        try:
            async with sessions() as session, session.begin():
                requeued = await requeue_stuck_runs(session, stuck_after)
            if requeued:
                log.warning("requeued %d stuck runs: %s", len(requeued), requeued)
        except Exception:
            log.exception("reaper pass failed")
        try:
            async with sessions() as session, session.begin():
                expired = await expire_overdue(session)
            if expired:
                log.info("nobody answered in time for %d runs: %s", len(expired), expired)
        except Exception:
            log.exception("expiring approvals failed")
        await wait_or_stop(stop, interval_seconds)


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    db = create_db_engine(settings)
    log.info("reaper started")
    try:
        await run_reaper(
            create_session_factory(db),
            asyncio.Event(),
            interval_seconds=settings.reaper_interval_seconds,
            stuck_after=timedelta(seconds=settings.stuck_after_seconds),
        )
    finally:
        await db.dispose()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
