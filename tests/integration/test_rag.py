import asyncio
import json
import random
import uuid

import pytest
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agents.llm.types import Reply, Request, ToolMessage, ToolRequest
from agents.loop import Agent, run_agent
from agents.rag.embed import WordHash
from agents.rag.store import add_document, search
from agents.tools.search_docs import search_docs
from engine.connections import SessionFactory
from engine.db import Chunk, Document
from engine.events import Json
from engine.runs import create_run
from engine.tools import CallInfo, InvalidToolArgs, Toolbox
from engine.worker import Worker, WorkerConfig
from engine.workflow import Registry, StepContext, StepResult, Workflow
from scripts.seed import ARTICLES, seed
from tests.integration.helpers import relaying, run_row, running, status_is, wait_until

WORDS = WordHash()


class Renamed(WordHash):
    name = "another-model"


async def test_search_finds_the_closest_passage(session: AsyncSession) -> None:
    tenant = uuid.uuid4().hex
    await add_document(session, WORDS, tenant, "Refunds", "Refunds take five days to arrive.")
    await add_document(session, WORDS, tenant, "Passwords", "Reset your password by email.")
    matches = await search(session, WORDS, tenant, "when do refunds arrive", 2)
    assert [match.title for match in matches] == ["Refunds", "Passwords"]
    assert matches[0].score > matches[1].score


async def test_small_tenant_is_found_behind_a_big_one(session: AsyncSession) -> None:
    big, small = uuid.uuid4().hex, uuid.uuid4().hex
    shuffled = random.Random(1)
    for number in range(150):
        filler = " ".join(f"word{shuffled.randrange(400)}" for _ in range(6))
        await add_document(session, WORDS, big, f"Refunds {number}", f"How refunds work {filler}")
    await add_document(session, WORDS, small, "Mine", "Refunds and a few unrelated words here.")
    # Pushes Postgres towards the vector index, which misses this article.
    for setting in ("enable_seqscan", "enable_sort", "enable_bitmapscan"):
        await session.execute(text(f"SET LOCAL {setting} = off"))
    matches = await search(session, WORDS, small, "how refunds work", 3)
    assert [match.title for match in matches] == ["Mine"]


async def test_adding_a_title_again_replaces_it(session: AsyncSession) -> None:
    tenant = uuid.uuid4().hex
    await add_document(session, WORDS, tenant, "Refunds", "Old words.\n\n" * 200)
    await add_document(session, WORDS, tenant, "Refunds", "New words.")
    contents = (
        await session.scalars(
            select(Chunk.content)
            .join(Document, Document.id == Chunk.document_id)
            .where(Document.tenant_id == tenant)
        )
    ).all()
    assert contents == ["New words."]
    count = await session.scalar(
        select(func.count()).select_from(Document).where(Document.tenant_id == tenant)
    )
    assert count == 1


async def test_vectors_from_another_embedder_are_ignored(session: AsyncSession) -> None:
    tenant = uuid.uuid4().hex
    await add_document(session, Renamed(), tenant, "Refunds", "Refunds take five days.")
    assert await search(session, WORDS, tenant, "refunds", 3) == []


async def titles(sessions: SessionFactory, tenant: str) -> list[str]:
    async with sessions() as session:
        return list(
            await session.scalars(select(Document.title).where(Document.tenant_id == tenant))
        )


async def test_two_uploads_at_once_leave_one_article(sessions: SessionFactory) -> None:
    tenant = uuid.uuid4().hex

    async def upload(words: str) -> None:
        async with sessions() as session, session.begin():
            await add_document(session, WORDS, tenant, "Refunds", words)
            await asyncio.sleep(0.05)

    await asyncio.gather(*(upload(f"Version {number}.") for number in range(5)))
    assert await titles(sessions, tenant) == ["Refunds"]


def call_info(tenant: str) -> CallInfo:
    return CallInfo(uuid.uuid4(), "a", uuid.uuid4().hex, tenant)


@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("how long until my refund arrives", "Refunds"),
        ("the password reset link did not come", "Signing in and passwords"),
        ("my card payment failed", "Failed payments"),
        ("export my projects as a zip", "Exporting your data"),
        ("switch to another plan", "Changing your plan"),
    ],
)
async def test_sample_articles_answer_common_questions(
    sessions: SessionFactory, question: str, title: str
) -> None:
    tenant = uuid.uuid4().hex
    assert await seed(sessions, tenant) == len(list(ARTICLES.glob("*.md")))
    found = await Toolbox(search_docs).run(
        sessions, "search_docs", {"query": question, "limit": 1}, call_info(tenant)
    )
    assert [result["title"] for result in found["results"]] == [title]


async def test_model_cannot_pick_the_tenant(sessions: SessionFactory) -> None:
    mine, theirs = uuid.uuid4().hex, uuid.uuid4().hex
    await seed(sessions, theirs)
    args = {"query": "refund", "tenant_id": theirs}
    found = await Toolbox(search_docs).run(sessions, "search_docs", args, call_info(mine))
    assert found == {"results": []}


@pytest.mark.parametrize("args", [{}, {"query": ""}, {"query": "x", "limit": 100}])
async def test_bad_searches_are_refused(sessions: SessionFactory, args: Json) -> None:
    with pytest.raises(InvalidToolArgs):
        await Toolbox(search_docs).run(sessions, "search_docs", args, call_info("t1"))


class Quote(BaseModel):
    text: str


async def quote_first_result(tenant_id: str, request: Json) -> Json:
    last = Request.model_validate(request).messages[-1]
    if isinstance(last, ToolMessage):
        results = json.loads(last.outputs[0].text)["results"]
        answer = Quote(text=results[0]["text"]).model_dump_json()
        reply = Reply(provider="fake", model="fake", stop="done", text=answer)
    else:
        call = ToolRequest(id="1", name="search_docs", args={"query": "refund time"})
        reply = Reply(provider="fake", model="fake", stop="tools", tool_calls=[call])
    return reply.model_dump(mode="json")


async def test_agent_answers_from_its_own_tenants_articles(
    sessions: SessionFactory, redis: Redis
) -> None:
    mine, theirs = uuid.uuid4().hex, uuid.uuid4().hex
    async with sessions() as session, session.begin():
        await add_document(session, WORDS, mine, "Refunds", "Our refund time is five days.")
        await add_document(session, WORDS, theirs, "Refunds", "Refund time: ninety days.")

    flow = Workflow("ask")
    agent = Agent("Answer from the articles.", Quote, (search_docs,))

    @flow.step("ask")
    async def ask(ctx: StepContext) -> StepResult:
        return StepResult((await run_agent(ctx, agent, "How long?")).answer.model_dump())

    async with sessions() as session, session.begin():
        run_id = await create_run(session, flow, {}, mine)
    worker = Worker(
        sessions,
        redis,
        Registry(flow),
        tools=Toolbox(search_docs),
        llm=quote_first_result,
        config=WorkerConfig(block_ms=50),
    )
    async with relaying(sessions, redis), running(worker):
        await wait_until(status_is(sessions, run_id, "completed"), seconds=30)
    assert (await run_row(sessions, run_id)).output == {"text": "Our refund time is five days."}
