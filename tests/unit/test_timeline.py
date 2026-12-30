import uuid
from datetime import UTC, datetime, timedelta

from engine.events import EventType, Json, RecordedEvent
from engine.timeline import timeline

RUN = uuid.uuid4()
START = datetime(2026, 1, 1, tzinfo=UTC)


def at(seconds: int) -> datetime:
    return START + timedelta(seconds=seconds)


def history(*events: tuple[EventType, Json]) -> list[RecordedEvent]:
    return [
        RecordedEvent(RUN, seq, type, payload, at(seq))
        for seq, (type, payload) in enumerate(events, start=1)
    ]


def llm(tokens_in: int, tokens_out: int, cost: float | None) -> tuple[EventType, Json]:
    used = {"tokens_in": tokens_in, "tokens_out": tokens_out, "cost_usd": cost}
    return EventType.LLM_CALLED, {"step_id": "draft", **used}


DRAFT: Json = {"step_id": "draft"}


def test_steps_show_when_they_ran_and_what_they_cost() -> None:
    seen = timeline(
        history(
            (EventType.RUN_CREATED, {}),
            (EventType.STEP_SCHEDULED, {**DRAFT, "attempt": 1}),
            (EventType.STEP_STARTED, DRAFT),
            llm(100, 10, 0.001),
            (EventType.STEP_FAILED, {**DRAFT, "error": "timeout"}),
            (EventType.STEP_SCHEDULED, {**DRAFT, "attempt": 2}),
            (EventType.STEP_STARTED, DRAFT),
            llm(200, 20, 0.002),
            (EventType.STEP_COMPLETED, {**DRAFT, "output": {"text": "Hi"}}),
            (EventType.STEP_SCHEDULED, {"step_id": "send", "attempt": 1}),
        )
    )
    draft, send = seen.steps
    assert (draft.status, draft.attempt, draft.error) == ("completed", 2, None)
    assert (draft.started_at, draft.finished_at) == (at(3), at(9))
    assert draft.output == {"text": "Hi"}
    assert (send.status, send.started_at) == ("scheduled", None)
    assert (seen.tokens_in, seen.tokens_out, seen.cost_usd) == (300, 30, 0.003)


def test_cost_is_unknown_if_any_call_has_no_price() -> None:
    created: tuple[EventType, Json] = (EventType.RUN_CREATED, {})
    assert timeline(history(created, llm(1, 1, None), llm(1, 1, 0.5))).cost_usd is None


def test_cancelling_ends_the_open_step() -> None:
    seen = timeline(
        history(
            (EventType.RUN_CREATED, {}),
            (EventType.STEP_SCHEDULED, DRAFT),
            (EventType.STEP_STARTED, DRAFT),
            (EventType.APPROVAL_REQUESTED, DRAFT),
            (EventType.RUN_CANCELLED, {}),
        )
    )
    assert [(step.status, step.finished_at) for step in seen.steps] == [("cancelled", at(5))]
