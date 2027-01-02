import asyncio
import base64
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from api import overview
from api.auth import Tenant
from api.errors import InvalidInput
from api.fields import Input, Text
from engine import events, runs
from engine.connections import SessionFactory
from engine.db import Run, Workflow
from engine.events import EventType, Json, RecordedEvent
from engine.state import TERMINAL, RunStatus, replay
from engine.timeline import StepStatus, timeline

router = APIRouter(prefix="/runs", tags=["runs"])

ENDINGS = {EventType.RUN_COMPLETED, EventType.RUN_FAILED, EventType.RUN_CANCELLED}
POLL_SECONDS = 0.5
PING_SECONDS = 15.0
LONGEST_TRAIL = 100

Action = Callable[[AsyncSession, uuid.UUID, str], Awaitable[None]]
Seq = Annotated[int, Field(ge=0, le=2**31 - 1)]


class RunIn(BaseModel):
    workflow: str
    input: Input


class RunBrief(BaseModel):
    id: uuid.UUID
    workflow: str
    workflow_version: int
    status: RunStatus
    current_step: str | None
    created_at: datetime
    updated_at: datetime


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: StepStatus
    attempt: int
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    output: Json | None


class RunOut(RunBrief):
    input: Json
    output: Json | None
    error: str | None
    steps: list[StepOut]
    tokens_in: int
    tokens_out: int
    cost_usd: float | None


class TrailEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    type: EventType
    step_id: str | None
    failed: bool


class RunListed(RunBrief):
    input: Json = Field(description="Long texts are cut short. The run itself has all of it.")
    output: Json | None = Field(description="Long texts are cut short here too.")
    error: str | None
    cost_usd: float | None
    trail: list[TrailEventOut] = Field(description="The run's latest events, oldest first.")


class RunPage(BaseModel):
    runs: list[RunListed]
    next_cursor: str | None


class TotalsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    started: int
    completed: int
    typical_seconds: float | None = Field(description="The median of the completed runs.")
    cost_usd: float | None = Field(description="Null when a model call has no known price.")
    hourly: list[int] = Field(description="Runs started in each hour, oldest first.")


class SummaryOut(BaseModel):
    last_day: TotalsOut
    by_status: dict[RunStatus, int]
    by_workflow: dict[str, int]


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    type: EventType
    payload: Json
    created_at: datetime


def brief(run: Run, workflow: Workflow) -> RunBrief:
    return RunBrief.model_validate(
        {
            "id": run.id,
            "workflow": workflow.name,
            "workflow_version": workflow.version,
            "status": run.status,
            "current_step": run.current_step,
            "created_at": run.created_at,
            "updated_at": run.updated_at,
        }
    )


async def listed(session: AsyncSession, found: list[tuple[Run, Workflow]]) -> list[RunListed]:
    trails = await overview.trails(session, [run.id for run, _ in found])
    return [
        RunListed(
            **brief(run, workflow).model_dump(),
            input=overview.shorten(run.input),
            output=overview.shorten(run.output),
            error=trails[run.id].error if run.status == "failed" else None,
            cost_usd=trails[run.id].cost_usd,
            trail=[
                TrailEventOut.model_validate(event)
                for event in trails[run.id].events[-LONGEST_TRAIL:]
            ],
        )
        for run, workflow in found
    ]


async def describe(sessions: SessionFactory, run_id: uuid.UUID, tenant: str) -> RunOut:
    async with sessions() as session:
        try:
            run, workflow = await runs.find_run(session, run_id, tenant)
        except runs.RunNotFound:
            raise HTTPException(404, "no such run") from None
        history = await events.load(session, run_id)
    state, seen = replay(run_id, history), timeline(history)
    # The log may be a moment newer than the row, so everything it knows comes from it.
    return RunOut(
        **brief(run, workflow).model_dump(exclude={"status", "current_step", "updated_at"}),
        status=state.status,
        current_step=state.current_step,
        updated_at=history[-1].created_at,
        input=state.input,
        output=state.output,
        error=state.error if state.status == "failed" else None,
        steps=[StepOut.model_validate(step) for step in seen.steps],
        tokens_in=seen.tokens_in,
        tokens_out=seen.tokens_out,
        cost_usd=seen.cost_usd,
    )


def to_cursor(run: RunBrief) -> str:
    return base64.urlsafe_b64encode(f"{run.created_at.isoformat()} {run.id}".encode()).decode()


def from_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        moment, _, run_id = base64.urlsafe_b64decode(cursor).decode().rpartition(" ")
        created_at = datetime.fromisoformat(moment)
        if created_at.tzinfo is None:
            raise ValueError("no time zone")
        return created_at, uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(400, "this cursor isn't one we gave out") from None


@router.post(
    "",
    status_code=201,
    responses={200: {"model": RunOut, "description": "This key already started this run."}},
)
async def start(
    request: Request,
    response: Response,
    tenant: Tenant,
    body: RunIn,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=200)],
) -> RunOut:
    """Starts a run. Send the same Idempotency-Key when you retry, and you get the same run."""
    workflow = request.app.state.registry.workflows.get(body.workflow)
    if workflow is None:
        raise HTTPException(404, f"no workflow named {body.workflow!r}")
    if workflow.input:
        try:
            workflow.input.model_validate(body.input)
        except ValidationError as error:
            raise InvalidInput(
                [
                    {**problem, "loc": ("body", "input", *problem["loc"])}
                    for problem in error.errors()
                ]
            ) from None
    try:
        async with request.app.state.sessions() as session, session.begin():
            run_id, new = await runs.create_run_once(
                session, workflow, body.input, tenant, idempotency_key
            )
    except runs.KeyReused as reused:
        raise HTTPException(409, str(reused)) from None
    if not new:
        response.status_code = 200
    response.headers["Location"] = f"/runs/{run_id}"
    return await describe(request.app.state.sessions, run_id, tenant)


@router.get("")
async def list_runs(
    request: Request,
    tenant: Tenant,
    status: RunStatus | None = None,
    workflow: Text | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RunPage:
    """Newest first. Pass `next_cursor` back as `cursor` for the next page."""
    after = from_cursor(cursor) if cursor else None
    async with request.app.state.sessions() as session:
        found = await runs.list_runs(
            session, tenant, status=status, workflow=workflow, after=after, limit=limit + 1
        )
        page = await listed(session, found[:limit])
    return RunPage(runs=page, next_cursor=to_cursor(page[-1]) if len(found) > limit else None)


@router.get("/summary")
async def summary(request: Request, tenant: Tenant, workflow: Text | None = None) -> SummaryOut:
    """Totals of the last 24 hours, and how many runs there are of each kind."""
    async with request.app.state.sessions() as session:
        return SummaryOut.model_validate(
            {
                "last_day": await overview.last_day(session, tenant, workflow),
                "by_status": await overview.count_by_status(session, tenant, workflow),
                "by_workflow": await overview.count_by_workflow(session, tenant),
            }
        )


@router.get("/search")
async def search(
    request: Request,
    tenant: Tenant,
    q: Annotated[Text, Query(min_length=1, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
) -> list[RunListed]:
    """Looks for every word in the runs' inputs. The start of a run's id works too."""
    async with request.app.state.sessions() as session:
        found = await overview.search_runs(session, tenant, q.split(), limit)
        return await listed(session, found)


@router.get("/{run_id}")
async def show(request: Request, tenant: Tenant, run_id: uuid.UUID) -> RunOut:
    return await describe(request.app.state.sessions, run_id, tenant)


@router.get("/{run_id}/events")
async def list_events(
    request: Request, tenant: Tenant, run_id: uuid.UUID, after: Annotated[Seq, Query()] = 0
) -> list[EventOut]:
    async with request.app.state.sessions() as session:
        try:
            await runs.find_run(session, run_id, tenant)
        except runs.RunNotFound:
            raise HTTPException(404, "no such run") from None
        found = await events.load(session, run_id, after)
    return [EventOut.model_validate(event) for event in found]


@router.get(
    "/{run_id}/stream",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}},
        204: {"description": "The run is over and you have seen all of it."},
    },
)
async def stream(
    request: Request,
    tenant: Tenant,
    run_id: uuid.UUID,
    after: Annotated[Seq, Query()] = 0,
    last_event_id: Annotated[Seq | None, Header()] = None,
) -> Response:
    """Sends the run's events as they happen, and ends when the run does. After a dropped
    connection, send Last-Event-ID to carry on from there. Browsers do that by themselves."""
    sessions: SessionFactory = request.app.state.sessions
    seen = after if last_event_id is None else last_event_id
    async with sessions() as session:
        try:
            run, _ = await runs.find_run(session, run_id, tenant)
        except runs.RunNotFound:
            raise HTTPException(404, "no such run") from None
        if run.status in TERMINAL and await events.last_seq(session, run_id) <= seen:
            # Tells a browser's EventSource to stop reconnecting.
            return Response(status_code=204)
    return StreamingResponse(
        follow(sessions, run_id, seen),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def follow(sessions: SessionFactory, run_id: uuid.UUID, seen: int) -> AsyncIterator[str]:
    quiet = 0.0
    while True:
        # Only held for the query, so many open streams don't use up the connections.
        async with sessions() as session:
            new = await events.load(session, run_id, seen)
        for event in new:
            yield as_message(event)
        if new:
            seen, quiet = new[-1].seq, 0.0
            if new[-1].type in ENDINGS:
                return
        elif quiet >= PING_SECONDS:
            # Proxies close connections that stay silent.
            yield ": still here\n\n"
            quiet = 0.0
        await asyncio.sleep(POLL_SECONDS)
        quiet += POLL_SECONDS


def as_message(event: RecordedEvent) -> str:
    data = EventOut.model_validate(event).model_dump(mode="json")
    return f"id: {event.seq}\ndata: {json.dumps(data)}\n\n"


@router.post("/{run_id}/cancel")
async def cancel(request: Request, tenant: Tenant, run_id: uuid.UUID) -> RunOut:
    """Nothing new starts after this. A tool call that is already under way can still finish."""
    return await change(request, tenant, run_id, runs.cancel_run)


@router.post("/{run_id}/replay")
async def replay_failed(request: Request, tenant: Tenant, run_id: uuid.UUID) -> RunOut:
    """Continues a failed run from the step that failed. Finished work isn't repeated."""
    return await change(request, tenant, run_id, runs.resume_run)


async def change(request: Request, tenant: str, run_id: uuid.UUID, action: Action) -> RunOut:
    sessions: SessionFactory = request.app.state.sessions
    try:
        async with sessions() as session, session.begin():
            await action(session, run_id, tenant)
    except runs.RunNotFound:
        raise HTTPException(404, "no such run") from None
    except runs.RunConflict as conflict:
        raise HTTPException(409, str(conflict)) from None
    return await describe(sessions, run_id, tenant)
