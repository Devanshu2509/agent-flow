import uuid
from datetime import timedelta

from sqlalchemy import func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import Run
from engine.db.models import ACTIVE_RUN_STATUSES


class LeaseLost(Exception):
    def __init__(self, run_id: uuid.UUID, owner: str) -> None:
        super().__init__(f"{owner} no longer holds the lease on run {run_id}")
        self.run_id = run_id
        self.owner = owner


async def acquire(session: AsyncSession, run_id: uuid.UUID, owner: str, ttl: timedelta) -> bool:
    result = await session.execute(
        update(Run)
        .where(
            Run.id == run_id,
            Run.status.in_(ACTIVE_RUN_STATUSES),
            or_(
                Run.lease_owner.is_(None),
                Run.lease_owner == owner,
                Run.lease_expires_at < func.now(),
            ),
        )
        .values(lease_owner=owner, lease_expires_at=func.now() + ttl)
        .returning(Run.id)
    )
    return result.first() is not None


async def renew(session: AsyncSession, run_id: uuid.UUID, owner: str, ttl: timedelta) -> bool:
    result = await session.execute(
        update(Run)
        .where(Run.id == run_id, Run.lease_owner == owner)
        .values(lease_expires_at=func.now() + ttl)
        .returning(Run.id)
    )
    return result.first() is not None


async def release(session: AsyncSession, run_id: uuid.UUID, owner: str) -> None:
    await session.execute(
        update(Run)
        .where(Run.id == run_id, Run.lease_owner == owner)
        .values(lease_owner=None, lease_expires_at=None)
    )
