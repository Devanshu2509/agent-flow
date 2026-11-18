import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import Event, Run
from tests.integration.factories import create_run


async def test_events_read_back_in_seq_order(session: AsyncSession) -> None:
    run = await create_run(session)
    payload = {"tool": "send_email", "args": {"to": ["a@example.com"], "subject": "héllo"}}
    session.add_all(
        [
            Event(run_id=run.id, seq=3, type="ToolCalled", payload=payload),
            Event(run_id=run.id, seq=1, type="RunCreated"),
            Event(run_id=run.id, seq=2, type="StepScheduled", payload={"attempt": 1}),
        ]
    )
    await session.flush()

    rows = (
        await session.scalars(select(Event).where(Event.run_id == run.id).order_by(Event.seq))
    ).all()

    assert [(e.seq, e.type) for e in rows] == [
        (1, "RunCreated"),
        (2, "StepScheduled"),
        (3, "ToolCalled"),
    ]
    assert rows[0].payload == {}
    assert rows[2].payload == payload


async def test_second_writer_with_same_seq_is_rejected(session: AsyncSession) -> None:
    run = await create_run(session)
    session.add(Event(run_id=run.id, seq=1, type="RunCreated"))
    await session.flush()

    session.add(Event(run_id=run.id, seq=1, type="RunCreated"))
    with pytest.raises(IntegrityError, match="uq_events_run_id_seq"):
        await session.flush()


async def test_seq_starts_at_one(session: AsyncSession) -> None:
    run = await create_run(session)

    session.add(Event(run_id=run.id, seq=0, type="RunCreated"))
    with pytest.raises(IntegrityError, match="ck_events_seq_positive"):
        await session.flush()


async def test_events_cannot_be_updated(session: AsyncSession) -> None:
    run = await create_run(session)
    session.add(Event(run_id=run.id, seq=1, type="RunCreated"))
    await session.flush()

    with pytest.raises(IntegrityError, match="append-only: UPDATE"):
        await session.execute(update(Event).where(Event.run_id == run.id).values(type="Edited"))


async def test_events_cannot_be_deleted(session: AsyncSession) -> None:
    run = await create_run(session)
    session.add(Event(run_id=run.id, seq=1, type="RunCreated"))
    await session.flush()

    with pytest.raises(IntegrityError, match="append-only: DELETE"):
        await session.execute(delete(Event).where(Event.run_id == run.id))


async def test_run_with_events_cannot_be_deleted(session: AsyncSession) -> None:
    run = await create_run(session)
    session.add(Event(run_id=run.id, seq=1, type="RunCreated"))
    await session.flush()

    with pytest.raises(IntegrityError, match="fk_events_run_id_runs"):
        await session.execute(delete(Run).where(Run.id == run.id))
