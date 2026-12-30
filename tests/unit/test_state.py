import uuid
from datetime import UTC, datetime

import pytest

from engine.events import EventType, Json, RecordedEvent
from engine.state import ReplayError, replay

RUN = uuid.uuid4()
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def history(*events: tuple[EventType, Json]) -> list[RecordedEvent]:
    return [
        RecordedEvent(run_id=RUN, seq=seq, type=type, payload=payload, created_at=NOW)
        for seq, (type, payload) in enumerate(events, start=1)
    ]


def test_empty_history_is_a_pending_run() -> None:
    state = replay(RUN, [])

    assert state.status == "pending"
    assert state.last_seq == 0


def test_completed_steps_and_output_are_rebuilt() -> None:
    state = replay(
        RUN,
        history(
            (EventType.RUN_CREATED, {"input": {"ticket": 42}}),
            (EventType.STEP_SCHEDULED, {"step_id": "search", "attempt": 1}),
            (EventType.STEP_STARTED, {"step_id": "search"}),
            (EventType.STEP_COMPLETED, {"step_id": "search", "output": {"hits": 3}}),
            (EventType.STEP_SCHEDULED, {"step_id": "draft", "attempt": 1}),
        ),
    )

    assert state.input == {"ticket": 42}
    assert state.status == "running"
    assert state.current_step == "draft"
    assert state.step_outputs == {"search": {"hits": 3}}
    assert state.last_seq == 5
    assert not state.finished


def test_retry_attempt_is_tracked() -> None:
    state = replay(
        RUN,
        history(
            (EventType.RUN_CREATED, {}),
            (EventType.STEP_SCHEDULED, {"step_id": "send", "attempt": 1}),
            (EventType.STEP_STARTED, {"step_id": "send"}),
            (EventType.STEP_FAILED, {"step_id": "send", "error": "timeout", "retry": True}),
            (EventType.STEP_SCHEDULED, {"step_id": "send", "attempt": 2}),
        ),
    )

    assert state.attempt == 2
    assert state.error == "timeout"


def test_approval_pauses_and_resumes_the_run() -> None:
    events = history(
        (EventType.RUN_CREATED, {}),
        (EventType.STEP_SCHEDULED, {"step_id": "approve"}),
        (EventType.STEP_STARTED, {"step_id": "approve"}),
        (EventType.APPROVAL_REQUESTED, {"step_id": "approve"}),
        (EventType.APPROVAL_DECIDED, {"step_id": "approve", "approved": True}),
    )

    assert replay(RUN, events[:4]).status == "waiting"
    assert replay(RUN, events).status == "running"


@pytest.mark.parametrize(
    ("last", "status"),
    [
        ((EventType.RUN_COMPLETED, {"output": {"sent": True}}), "completed"),
        ((EventType.RUN_FAILED, {"error": "gave up"}), "failed"),
        ((EventType.RUN_CANCELLED, {}), "cancelled"),
    ],
)
def test_terminal_events_finish_the_run(last: tuple[EventType, Json], status: str) -> None:
    state = replay(RUN, history((EventType.RUN_CREATED, {}), last))

    assert state.status == status
    assert state.finished


def test_nothing_may_follow_a_terminal_event() -> None:
    events = history(
        (EventType.RUN_CREATED, {}),
        (EventType.RUN_COMPLETED, {}),
        (EventType.STEP_SCHEDULED, {"step_id": "late"}),
    )

    with pytest.raises(ReplayError, match="already completed"):
        replay(RUN, events)


def failed_while(*during: tuple[EventType, Json]) -> list[RecordedEvent]:
    return history(
        (EventType.RUN_CREATED, {}),
        (EventType.STEP_SCHEDULED, {"step_id": "send", "attempt": 3}),
        (EventType.STEP_STARTED, {"step_id": "send"}),
        (EventType.MARKER_RECORDED, {"step_id": "send", "kind": "uuid", "value": "abc"}),
        (EventType.TOOL_CALLED, {"step_id": "send", "tool": "mail", "idempotency_key": "k"}),
        *during,
        (EventType.STEP_FAILED, {"step_id": "send", "error": "no"}),
        (EventType.RUN_FAILED, {"error": "no"}),
        (EventType.RUN_RESUMED, {}),
        (EventType.STEP_SCHEDULED, {"step_id": "send", "attempt": 1}),
    )


def test_resumed_run_keeps_what_was_recorded() -> None:
    result = (EventType.TOOL_RESULT, {"step_id": "send", "tool": "mail", "result": {"id": 1}})
    state = replay(RUN, failed_while(result))

    assert (state.status, state.error, state.attempt) == ("running", None, 1)
    marker, tool = state.step_records["send"]
    assert marker.value == "abc"
    assert (tool.done, tool.value) == (True, {"id": 1})


def test_resumed_run_makes_the_failed_call_again_with_the_same_key() -> None:
    refused = (EventType.TOOL_RESULT, {"step_id": "send", "tool": "mail", "error": "down"})
    state = replay(RUN, failed_while(refused))

    marker, tool = state.step_records["send"]
    assert marker.done
    assert (tool.done, tool.error, tool.key) == (False, None, "k")


@pytest.mark.parametrize("last", [EventType.RUN_COMPLETED, EventType.RUN_CANCELLED])
def test_only_a_failed_run_can_resume(last: EventType) -> None:
    events = history((EventType.RUN_CREATED, {}), (last, {}), (EventType.RUN_RESUMED, {}))
    with pytest.raises(ReplayError, match="RunResumed on a run that is"):
        replay(RUN, events)


def test_a_gap_in_seq_is_rejected() -> None:
    events = history((EventType.RUN_CREATED, {}), (EventType.STEP_SCHEDULED, {"step_id": "a"}))
    gapped = [events[0], RecordedEvent(RUN, 3, EventType.STEP_STARTED, {}, NOW)]

    with pytest.raises(ReplayError, match="expected seq 2, got 3"):
        replay(RUN, gapped)


def test_history_must_start_with_run_created() -> None:
    with pytest.raises(ReplayError, match="RunCreated must be the first"):
        replay(RUN, history((EventType.STEP_SCHEDULED, {"step_id": "a"})))


def test_events_from_another_run_are_rejected() -> None:
    stranger = RecordedEvent(uuid.uuid4(), 1, EventType.RUN_CREATED, {}, NOW)

    with pytest.raises(ReplayError, match="applied to run"):
        replay(RUN, [stranger])
