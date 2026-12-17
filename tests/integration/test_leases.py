from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from engine import leases
from engine.db import Run
from tests.integration.factories import create_run

TTL = timedelta(seconds=30)
EXPIRED = timedelta(seconds=-1)


async def test_only_one_owner_at_a_time(session: AsyncSession) -> None:
    run = await create_run(session)

    assert await leases.acquire(session, run.id, "a", TTL)
    assert not await leases.acquire(session, run.id, "b", TTL)
    assert await leases.acquire(session, run.id, "a", TTL)


async def test_expired_lease_can_be_taken_over(session: AsyncSession) -> None:
    run = await create_run(session)
    await leases.acquire(session, run.id, "a", EXPIRED)

    assert await leases.acquire(session, run.id, "b", TTL)
    assert not await leases.renew(session, run.id, "a", TTL)
    assert await leases.renew(session, run.id, "b", TTL)


async def test_release_only_by_owner(session: AsyncSession) -> None:
    run = await create_run(session)
    await leases.acquire(session, run.id, "a", TTL)

    await leases.release(session, run.id, "b")
    assert await session.scalar(select(Run.lease_owner).where(Run.id == run.id)) == "a"

    await leases.release(session, run.id, "a")
    assert await leases.acquire(session, run.id, "b", TTL)


async def test_finished_runs_cannot_be_leased(session: AsyncSession) -> None:
    run = await create_run(session)
    await session.execute(update(Run).where(Run.id == run.id).values(status="completed"))

    assert not await leases.acquire(session, run.id, "a", TTL)
