import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import Chunk, Document, Run, ToolCall
from engine.db.models import EMBEDDING_DIMENSIONS
from tests.integration.factories import create_run


async def test_run_idempotency_key_is_unique_per_tenant(session: AsyncSession) -> None:
    first = await create_run(session)
    first.idempotency_key = "client-key"
    session.add(
        Run(tenant_id="t2", workflow_id=first.workflow_id, input={}, idempotency_key="client-key")
    )
    await session.flush()

    session.add(
        Run(tenant_id="t1", workflow_id=first.workflow_id, input={}, idempotency_key="client-key")
    )
    with pytest.raises(IntegrityError, match="uq_runs_tenant_id_idempotency_key"):
        await session.flush()


async def test_run_status_must_be_known(session: AsyncSession) -> None:
    run = await create_run(session)

    with pytest.raises(IntegrityError, match="ck_runs_status"):
        await session.execute(update(Run).where(Run.id == run.id).values(status="exploded"))


async def test_tool_call_idempotency_key_is_unique(session: AsyncSession) -> None:
    run = await create_run(session)
    call = {"run_id": run.id, "step_id": "s1", "tool_name": "send_email", "request": {}}
    session.add(ToolCall(**call, idempotency_key="k1"))
    await session.flush()

    session.add(ToolCall(**call, idempotency_key="k1"))
    with pytest.raises(IntegrityError, match="uq_tool_calls_idempotency_key"):
        await session.flush()


def one_hot(index: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[index] = 1.0
    return vector


async def test_chunks_are_ranked_by_cosine_distance(session: AsyncSession) -> None:
    document = Document(tenant_id="t1", title="faq", content="")
    session.add(document)
    await session.flush()
    session.add_all(
        [
            Chunk(document_id=document.id, chunk_index=0, content="refunds", embedding=one_hot(0)),
            Chunk(document_id=document.id, chunk_index=1, content="shipping", embedding=one_hot(1)),
        ]
    )
    await session.flush()

    query = [0.1] * EMBEDDING_DIMENSIONS
    query[1] = 0.9
    nearest = await session.scalars(
        select(Chunk.content).order_by(Chunk.embedding.cosine_distance(query)).limit(2)
    )

    assert nearest.all() == ["shipping", "refunds"]
