import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from agents.rag.embed import WordHash
from agents.rag.store import search
from api.main import create_app
from api.routes import runs as run_routes
from engine import events
from engine.config import Settings
from engine.connections import SessionFactory
from engine.db import Event
from engine.events import EventType, NewEvent
from engine.worker import Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from tests.integration.factories import create_run
from tests.integration.helpers import relaying, running

MINE = {"X-API-Key": "key-one"}
THEIRS = {"X-API-Key": "key-two"}


class Name(BaseModel):
    name: str = Field(min_length=1)


hello = Workflow("hello", input=Name)
gate = asyncio.Event()


@hello.step("greet")
async def greet(ctx: StepContext) -> StepResult:
    return StepResult({"text": f"Hello {ctx.input['name']}"}, next_step="wait")


@hello.step("wait")
async def wait(ctx: StepContext) -> StepResult:
    if ctx.input["name"] == "Slow":
        await gate.wait()
    return StepResult(ctx.outputs["greet"])


@pytest.fixture
async def api(api_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A real server, because the test client can't read a stream while it is being sent."""
    app = create_app(api_settings, Registry(hello))
    server = uvicorn.Server(
        uvicorn.Config(app, port=0, log_level="warning", timeout_graceful_shutdown=1)
    )
    serving = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", headers=MINE, timeout=20
    ) as client:
        yield client
    server.should_exit = True
    await serving


async def start(
    api: httpx.AsyncClient, name: str = "Asha", key: str | None = None
) -> httpx.Response:
    return await api.post(
        "/runs",
        json={"workflow": "hello", "input": {"name": name}},
        headers={"Idempotency-Key": key or uuid.uuid4().hex},
    )


async def read(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    async for line in response.aiter_lines():
        if line.startswith("data: "):
            yield json.loads(line.removeprefix("data: "))


@asynccontextmanager
async def working(sessions: SessionFactory, redis: Redis) -> AsyncIterator[None]:
    worker = Worker(sessions, redis, Registry(hello), config=WorkerConfig(block_ms=50))
    async with relaying(sessions, redis), running(worker):
        yield


async def test_starting_a_run(api: httpx.AsyncClient) -> None:
    key = uuid.uuid4().hex
    first = await start(api, key=key)
    assert first.status_code == 201
    run = first.json()
    assert first.headers["Location"] == f"/runs/{run['id']}"
    assert (run["workflow"], run["status"], run["input"]) == ("hello", "pending", {"name": "Asha"})
    assert [(step["id"], step["status"]) for step in run["steps"]] == [("greet", "scheduled")]

    again = await start(api, key=key)
    assert (again.status_code, again.json()["id"]) == (200, run["id"])
    changed = await start(api, "Ben", key)
    assert (changed.status_code, changed.json()["error"]["code"]) == (409, "conflict")


@pytest.mark.parametrize(
    ("body", "status", "field"),
    [
        ('{"workflow": "hello", "input": {}}', 422, "body.input.name"),
        ('{"workflow": "hello", "input": {"name": ""}}', 422, "body.input.name"),
        ('{"workflow": "hello", "input": {"name": "a\\u0000"}}', 422, "body.input"),
        ('{"workflow": "hello", "input": {"name": "a", "n": NaN}}', 422, "body.input"),
        ('{"workflow": "hello"}', 422, "body.input"),
        ('{"workflow": "nope", "input": {}}', 404, None),
    ],
)
async def test_bad_requests_start_nothing(
    api: httpx.AsyncClient, body: str, status: int, field: str | None
) -> None:
    before = (await api.get("/runs")).json()["runs"][:1]
    headers = {"Idempotency-Key": uuid.uuid4().hex, "Content-Type": "application/json"}
    refused = await api.post("/runs", content=body, headers=headers)
    assert refused.status_code == status, refused.text
    fields = [detail["field"] for detail in refused.json()["error"]["details"]]
    assert fields == ([field] if field else [])
    assert (await api.get("/runs")).json()["runs"][:1] == before


async def test_a_run_needs_an_idempotency_key(api: httpx.AsyncClient) -> None:
    refused = await api.post("/runs", json={"workflow": "hello", "input": {"name": "Asha"}})
    assert refused.status_code == 422
    assert refused.json()["error"]["details"][0]["field"] == "header.idempotency-key"


async def test_other_tenants_see_nothing(api: httpx.AsyncClient) -> None:
    run_id = (await start(api)).json()["id"]
    listed = (await api.get("/runs?limit=100", headers=THEIRS)).json()["runs"]
    assert run_id not in {run["id"] for run in listed}
    for method, path in (
        ("GET", ""),
        ("GET", "/events"),
        ("GET", "/stream"),
        ("POST", "/cancel"),
        ("POST", "/replay"),
    ):
        for headers, status in ((THEIRS, 404), ({"X-API-Key": "nope"}, 401)):
            answer = await api.request(method, f"/runs/{run_id}{path}", headers=headers)
            assert answer.status_code == status, (method, path)
    assert (await api.get(f"/runs/{run_id}")).json()["status"] == "pending"


async def test_listing_page_by_page(api: httpx.AsyncClient) -> None:
    created = [(await start(api, name)).json()["id"] for name in ("A", "B", "C", "D", "E")]
    await api.post(f"/runs/{created[4]}/cancel")

    first = (await api.get("/runs", params={"limit": 3})).json()
    assert [run["id"] for run in first["runs"]] == created[:1:-1]
    second = await api.get("/runs", params={"limit": 2, "cursor": first["next_cursor"]})
    assert [run["id"] for run in second.json()["runs"]] == created[1::-1]

    newest = await api.get("/runs", params={"status": "cancelled", "limit": 1})
    assert [run["id"] for run in newest.json()["runs"]] == [created[4]]
    nothing = await api.get("/runs", params={"workflow": "nope"})
    assert nothing.json() == {"runs": [], "next_cursor": None}
    for wrong in ("nonsense", "////", "MjAyNg=="):
        assert (await api.get("/runs", params={"cursor": wrong})).status_code == 400
    assert (await api.get("/runs", params={"workflow": "a\x00"})).status_code == 422


async def test_listed_runs_say_what_happened(
    api: httpx.AsyncClient, sessions: SessionFactory
) -> None:
    async def add(run_id: str, *more: tuple[EventType, dict[str, Any]]) -> None:
        async with sessions() as session, session.begin():
            seq = await events.last_seq(session, uuid.UUID(run_id))
            await events.append(
                session, uuid.UUID(run_id), seq, [NewEvent(kind, payload) for kind, payload in more]
            )

    def asked_model(cost: float | None) -> tuple[EventType, dict[str, Any]]:
        return EventType.LLM_CALLED, {"step_id": "greet", "cost_usd": cost}

    priced, unpriced = [(await start(api, name)).json()["id"] for name in ("Priced", "x" * 400)]
    failure = {"step_id": "greet", "attempt": 1, "error": "crm timed out"}
    await add(priced, asked_model(0.01), (EventType.STEP_FAILED, failure), asked_model(0.002))
    await add(unpriced, asked_model(0.01), asked_model(None))

    newest = (await api.get("/runs", params={"limit": 2})).json()["runs"]
    assert [run["id"] for run in newest] == [unpriced, priced]
    assert newest[0]["input"]["name"] == "x" * 300 + "…"
    assert [run["cost_usd"] for run in newest] == [None, 0.012]
    assert [(event["type"], event["failed"]) for event in newest[1]["trail"]] == [
        ("RunCreated", False),
        ("StepScheduled", False),
        ("LLMCalled", False),
        ("StepFailed", True),
        ("LLMCalled", False),
    ]
    # It is still going, so an earlier failure isn't why it ended.
    assert newest[1]["error"] is None


async def test_searching_runs(api: httpx.AsyncClient) -> None:
    mark = uuid.uuid4().hex[:12]
    first = (await start(api, f"Asha Rao {mark}")).json()["id"]
    second = (await start(api, f"100% {mark}_b")).json()["id"]

    async def found(text: str, headers: dict[str, str] = MINE) -> list[str]:
        answer = await api.get("/runs/search", params={"q": text}, headers=headers)
        assert answer.status_code == 200
        return [run["id"] for run in answer.json()]

    assert await found(mark.upper()) == [second, first]
    assert await found(f"rao {mark}") == [first]
    assert await found(f"rao 100% {mark}") == []
    # These mean something to LIKE, but not to the person typing.
    assert await found(f"{mark}_") == [second]
    assert await found(f"% {mark}") == [second]
    assert await found(first[:13].upper()) == [first]
    assert await found(mark, THEIRS) == []
    for wrong in ("", "x" * 101, "a\x00"):
        assert (await api.get("/runs/search", params={"q": wrong})).status_code == 422


async def test_summary_counts_the_last_day(
    api_settings: Settings, sessions: SessionFactory
) -> None:
    tenant = f"tenant-{uuid.uuid4().hex}"
    now = datetime.now(UTC)
    # Status, hours since it started, seconds it took and what its model call cost.
    past: list[tuple[str, float, int, float | None]] = [
        ("completed", 0.2, 10, 0.01),
        ("completed", 5.5, 20, 0.02),
        ("completed", 23.9, 90, None),
        ("failed", 5.2, 500, None),
        ("completed", 30, 9000, 5.0),
    ]
    async with sessions() as session, session.begin():
        for status, hours, seconds, cost in past:
            run = await create_run(session, tenant)
            run.status = status
            run.created_at = now - timedelta(hours=hours)
            run.updated_at = run.created_at + timedelta(seconds=seconds)
            if cost is not None:
                session.add(
                    Event(run_id=run.id, seq=1, type="LLMCalled", payload={"cost_usd": cost})
                )

    settings = api_settings.model_copy(update={"api_keys": {"key": tenant}})
    app = create_app(settings, Registry(hello))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test", headers={"X-API-Key": "key"}
        ) as client,
    ):
        summary = (await client.get("/runs/summary")).json()
        [name, *_] = summary["by_workflow"]
        one = (await client.get("/runs/summary", params={"workflow": name})).json()

        async with sessions() as session, session.begin():
            run = await create_run(session, tenant)
            session.add(Event(run_id=run.id, seq=1, type="LLMCalled", payload={"cost_usd": None}))
        unpriced = (await client.get("/runs/summary")).json()["last_day"]

    day = summary["last_day"]
    assert (day["started"], day["completed"], day["cost_usd"]) == (4, 3, 0.03)
    assert day["typical_seconds"] == 20
    assert {hour: count for hour, count in enumerate(day["hourly"]) if count} == {
        0: 1,
        18: 2,
        23: 1,
    }
    assert summary["by_status"] == {"completed": 4, "failed": 1}
    assert list(summary["by_workflow"].values()) == [1] * 5
    assert sum(one["by_status"].values()) == 1
    assert len(one["by_workflow"]) == 5
    assert (unpriced["started"], unpriced["cost_usd"]) == (5, None)


async def test_stream_is_live_and_survives_a_dropped_connection(
    api: httpx.AsyncClient, sessions: SessionFactory, redis: Redis
) -> None:
    gate.clear()
    run_id = (await start(api, "Slow")).json()["id"]
    url = f"/runs/{run_id}/stream"
    seen: list[dict[str, Any]] = []
    async with working(sessions, redis):
        async with asyncio.timeout(15), api.stream("GET", url) as response:
            assert response.headers["content-type"].startswith("text/event-stream")
            async for event in read(response):
                seen.append(event)
                # The step can't finish yet, so this arrived while the run was still going.
                if event["type"] == "StepStarted" and event["payload"]["step_id"] == "wait":
                    break
        gate.set()
        position = {"Last-Event-ID": str(seen[-1]["seq"])}
        async with asyncio.timeout(15), api.stream("GET", url, headers=position) as response:
            seen += [event async for event in read(response)]

    assert [event["seq"] for event in seen] == list(range(1, len(seen) + 1))
    assert seen[-1]["type"] == "RunCompleted"
    assert seen == (await api.get(f"/runs/{run_id}/events")).json()
    later = (await api.get(f"/runs/{run_id}/events", params={"after": 3})).json()
    assert later == seen[3:]

    run = (await api.get(f"/runs/{run_id}")).json()
    assert (run["status"], run["output"]) == ("completed", {"text": "Hello Slow"})
    assert [step["status"] for step in run["steps"]] == ["completed", "completed"]

    over = await api.get(url, headers={"Last-Event-ID": str(seen[-1]["seq"])})
    assert (over.status_code, over.content) == (204, b"")
    assert (await api.get(url, headers={"Last-Event-ID": "9" * 20})).status_code == 422
    assert (await api.post(f"/runs/{run_id}/cancel")).status_code == 409
    assert (await api.post(f"/runs/{run_id}/replay")).status_code == 409


async def test_many_open_streams_leave_room_for_other_requests(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_routes, "PING_SECONDS", 1.0)
    run_id = (await start(api)).json()["id"]
    watching = 0

    async def watch() -> list[str]:
        nonlocal watching
        lines = []
        async with api.stream("GET", f"/runs/{run_id}/stream") as response:
            watching += 1
            async for line in response.aiter_lines():
                lines.append(line)
        return lines

    streams = [asyncio.create_task(watch()) for _ in range(40)]
    async with asyncio.timeout(20):
        while watching < 40:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        await asyncio.sleep(1.5)
        cancelled = await api.post(f"/runs/{run_id}/cancel")
        assert (cancelled.status_code, cancelled.json()["status"]) == (200, "cancelled")
        results = await asyncio.gather(*streams)
    for lines in results:
        assert ": still here" in lines
        assert "RunCancelled" in lines[-2]


async def test_workflows_say_what_input_they_need(api: httpx.AsyncClient) -> None:
    [found] = (await api.get("/workflows")).json()
    assert (found["name"], found["steps"]) == ("hello", ["greet", "wait"])
    assert found["input_schema"]["required"] == ["name"]


async def test_uploaded_article_can_be_searched(
    api: httpx.AsyncClient, sessions: SessionFactory
) -> None:
    title = f"Parking {uuid.uuid4().hex}"
    article = {"title": f" {title} ", "content": "Visitors park behind the building."}
    created = await api.post("/documents", json=article)
    assert (created.status_code, created.json()["title"]) == (201, title)
    for content in ("  ", "x" * 100_001, "a\x00"):
        wrong = await api.post("/documents", json={"title": "T", "content": content})
        assert wrong.status_code == 422
    async with sessions() as session:
        [match] = await search(session, WordHash(), "tenant-one", "where do visitors park", 1)
        hidden = await search(session, WordHash(), "tenant-two", "where do visitors park", 1)
    assert match.title == title
    assert title not in {other.title for other in hidden}
