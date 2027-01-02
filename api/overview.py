import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import Float, Text, case, cast, exists, extract, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import Event, Run, Workflow
from engine.events import EventType

HOURS = 24
LONGEST_TEXT = 300


@dataclass
class TrailEvent:
    type: EventType
    step_id: str | None
    failed: bool


@dataclass
class Trail:
    """What happened in a run, without the payloads."""

    events: list[TrailEvent] = field(default_factory=list)
    error: str | None = None
    # None once a model call has no known price.
    cost_usd: float | None = 0


@dataclass
class Totals:
    started: int
    completed: int
    typical_seconds: float | None
    cost_usd: float | None
    hourly: list[int]


async def trails(session: AsyncSession, run_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Trail]:
    found: dict[uuid.UUID, Trail] = defaultdict(Trail)
    rows = await session.execute(
        select(
            Event.run_id,
            Event.type,
            Event.payload["step_id"].astext,
            Event.payload["error"].astext,
            Event.payload["cost_usd"].astext,
        )
        .where(Event.run_id.in_(run_ids))
        .order_by(Event.run_id, Event.seq)
    )
    for run_id, kind, step_id, error, cost in rows:
        trail = found[run_id]
        trail.events.append(TrailEvent(EventType(kind), step_id, error is not None))
        trail.error = error or trail.error
        if kind == EventType.LLM_CALLED:
            if cost is None or trail.cost_usd is None:
                trail.cost_usd = None
            else:
                trail.cost_usd = round(trail.cost_usd + float(cost), 6)
    return found


async def search_runs(
    session: AsyncSession, tenant_id: str, words: Sequence[str], limit: int
) -> list[tuple[Run, Workflow]]:
    """Runs where every word is somewhere in the input, or starts the run's id. Newest first."""
    query = (
        select(Run, Workflow)
        .join(Workflow, Workflow.id == Run.workflow_id)
        .where(Run.tenant_id == tenant_id)
        .order_by(Run.created_at.desc(), Run.id)
        .limit(limit)
    )
    for word in words:
        entry = func.jsonb_each_text(Run.input).table_valued("key", "value")
        query = query.where(
            or_(
                exists().where(entry.c.value.icontains(word, autoescape=True)),
                cast(Run.id, Text).startswith(word.lower(), autoescape=True),
            )
        )
    return [(run, workflow) for run, workflow in await session.execute(query)]


async def last_day(session: AsyncSession, tenant_id: str, workflow: str | None) -> Totals:
    age = extract("epoch", func.now() - Run.created_at)
    hours_ago = func.least(func.floor(age / 3600), HOURS - 1)
    recent = (
        select(
            Run.id,
            Run.status,
            hours_ago.label("hours_ago"),
            extract("epoch", Run.updated_at - Run.created_at).label("seconds"),
        )
        .join(Workflow, Workflow.id == Run.workflow_id)
        .where(Run.tenant_id == tenant_id, Run.created_at > func.now() - timedelta(hours=HOURS))
    )
    if workflow:
        recent = recent.where(Workflow.name == workflow)
    runs = recent.cte("recent")

    done = runs.c.status == "completed"
    started, completed, typical = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(done),
                func.percentile_cont(0.5).within_group(runs.c.seconds).filter(done),
            ).select_from(runs)
        )
    ).one()
    hourly = [0] * HOURS
    for hours, count in await session.execute(
        select(runs.c.hours_ago, func.count()).group_by(runs.c.hours_ago)
    ):
        hourly[HOURS - 1 - int(hours)] = count

    price = Event.payload["cost_usd"].astext
    cost, unknown = (
        await session.execute(
            select(
                func.coalesce(func.sum(cast(price, Float)), 0),
                func.coalesce(func.sum(case((price.is_(None), 1), else_=0)), 0),
            )
            .select_from(Event)
            .join(runs, runs.c.id == Event.run_id)
            .where(Event.type == EventType.LLM_CALLED)
        )
    ).one()
    return Totals(
        started=started,
        completed=completed,
        typical_seconds=None if typical is None else float(typical),
        cost_usd=None if unknown else round(cost, 6),
        hourly=hourly,
    )


async def count_by_status(
    session: AsyncSession, tenant_id: str, workflow: str | None
) -> dict[str, int]:
    query = select(Run.status, func.count()).where(Run.tenant_id == tenant_id).group_by(Run.status)
    if workflow:
        query = query.join(Workflow, Workflow.id == Run.workflow_id).where(
            Workflow.name == workflow
        )
    return {status: count for status, count in await session.execute(query)}


async def count_by_workflow(session: AsyncSession, tenant_id: str) -> dict[str, int]:
    query = (
        select(Workflow.name, func.count())
        .join(Run, Run.workflow_id == Workflow.id)
        .where(Run.tenant_id == tenant_id)
        .group_by(Workflow.name)
    )
    return {name: count for name, count in await session.execute(query)}


def shorten(value: Any) -> Any:
    """The same value with its long texts cut, so a list of runs stays small."""
    if isinstance(value, str) and len(value) > LONGEST_TEXT:
        return value[:LONGEST_TEXT].rstrip() + "…"
    if isinstance(value, dict):
        return {key: shorten(each) for key, each in value.items()}
    if isinstance(value, list):
        return [shorten(each) for each in value]
    return value
