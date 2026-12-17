import asyncio
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from engine import events
from engine.events import ConcurrencyError, EventType, NewEvent
from engine.state import replay
from tests.integration.factories import create_run


async def test_first_append_starts_at_seq_one(session: AsyncSession) -> None:
    run = await create_run(session)

    recorded = await events.append(
        session,
        run.id,
        expected_seq=0,
        events=[
            NewEvent(EventType.RUN_CREATED, {"input": {"ticket": 7}}),
            NewEvent(EventType.STEP_SCHEDULED, {"step_id": "search", "attempt": 1}),
        ],
    )

    assert [(e.seq, e.type) for e in recorded] == [
        (1, EventType.RUN_CREATED),
        (2, EventType.STEP_SCHEDULED),
    ]
    assert await events.last_seq(session, run.id) == 2


async def test_load_returns_events_in_order_and_after_a_seq(session: AsyncSession) -> None:
    run = await create_run(session)
    await events.append(session, run.id, 0, [NewEvent(EventType.RUN_CREATED)])
    await events.append(session, run.id, 1, [NewEvent(EventType.STEP_SCHEDULED, {"step_id": "a"})])
    await events.append(session, run.id, 2, [NewEvent(EventType.STEP_STARTED)])

    everything = await events.load(session, run.id)
    newer = await events.load(session, run.id, after_seq=1)

    assert [e.seq for e in everything] == [1, 2, 3]
    assert [e.type for e in newer] == [EventType.STEP_SCHEDULED, EventType.STEP_STARTED]


async def test_last_seq_of_a_run_without_events_is_zero(session: AsyncSession) -> None:
    run = await create_run(session)

    assert await events.last_seq(session, run.id) == 0
    assert await events.load(session, run.id) == []


async def test_stale_expected_seq_raises_and_keeps_the_session_usable(
    session: AsyncSession,
) -> None:
    run = await create_run(session)
    await events.append(session, run.id, 0, [NewEvent(EventType.RUN_CREATED)])

    with pytest.raises(ConcurrencyError) as caught:
        await events.append(session, run.id, 0, [NewEvent(EventType.RUN_CREATED)])

    assert caught.value.expected_seq == 0
    assert await events.last_seq(session, run.id) == 1


async def test_a_failed_batch_writes_nothing(session: AsyncSession) -> None:
    run = await create_run(session)
    await events.append(
        session, run.id, 0, [NewEvent(EventType.RUN_CREATED), NewEvent(EventType.STEP_STARTED)]
    )

    with pytest.raises(ConcurrencyError):
        await events.append(
            session,
            run.id,
            expected_seq=1,
            events=[NewEvent(EventType.STEP_COMPLETED), NewEvent(EventType.RUN_COMPLETED)],
        )

    assert [e.type for e in await events.load(session, run.id)] == [
        EventType.RUN_CREATED,
        EventType.STEP_STARTED,
    ]


@pytest.mark.parametrize(
    ("expected_seq", "batch", "message"),
    [(-1, [NewEvent(EventType.RUN_CREATED)], "negative"), (0, [], "nothing to append")],
)
async def test_bad_arguments_are_rejected(
    session: AsyncSession, expected_seq: int, batch: list[NewEvent], message: str
) -> None:
    run = await create_run(session)

    with pytest.raises(ValueError, match=message):
        await events.append(session, run.id, expected_seq, batch)


async def test_appended_history_replays_into_state(session: AsyncSession) -> None:
    run = await create_run(session)
    await events.append(
        session,
        run.id,
        0,
        [
            NewEvent(EventType.RUN_CREATED, {"input": {"ticket": 7}}),
            NewEvent(EventType.STEP_SCHEDULED, {"step_id": "search", "attempt": 1}),
            NewEvent(EventType.STEP_STARTED, {"step_id": "search"}),
            NewEvent(EventType.STEP_COMPLETED, {"step_id": "search", "output": {"hits": 2}}),
        ],
    )

    state = replay(run.id, await events.load(session, run.id))

    assert state.status == "running"
    assert state.step_outputs == {"search": {"hits": 2}}
    assert state.last_seq == 4


async def test_two_workers_racing_for_the_same_seq_only_one_wins(db_engine: AsyncEngine) -> None:
    async with AsyncSession(db_engine) as setup:
        run_id = (await create_run(setup, tenant_id=f"race-{uuid.uuid4()}")).id
        await events.append(setup, run_id, 0, [NewEvent(EventType.RUN_CREATED)])
        await setup.commit()

    async def worker(name: str) -> str:
        async with AsyncSession(db_engine) as session:
            await events.append(
                session, run_id, 1, [NewEvent(EventType.STEP_STARTED, {"worker": name})]
            )
            await session.commit()
            return name

    results = await asyncio.gather(worker("a"), worker("b"), return_exceptions=True)

    winners = [r for r in results if isinstance(r, str)]
    losers = [r for r in results if isinstance(r, ConcurrencyError)]
    assert len(winners) == 1
    assert len(losers) == 1

    async with AsyncSession(db_engine) as check:
        history = await events.load(check, run_id)
    assert [e.seq for e in history] == [1, 2]
    assert history[1].payload == {"worker": winners[0]}
