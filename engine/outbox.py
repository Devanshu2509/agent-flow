import json

from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import OutboxMessage
from engine.events import Json

STEPS_STREAM = "agentflow:steps"


def enqueue(session: AsyncSession, stream: str, payload: Json) -> None:
    session.add(OutboxMessage(stream=stream, payload=payload))


async def publish_pending(session: AsyncSession, redis: Redis, limit: int = 100) -> int:
    rows = (
        await session.execute(
            select(OutboxMessage.id, OutboxMessage.stream, OutboxMessage.payload)
            .where(OutboxMessage.published_at.is_(None))
            .order_by(OutboxMessage.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not rows:
        return 0

    async with redis.pipeline(transaction=False) as pipe:
        for row in rows:
            pipe.xadd(row.stream, {"outbox_id": str(row.id), "payload": json.dumps(row.payload)})
        await pipe.execute()

    await session.execute(
        update(OutboxMessage)
        .where(OutboxMessage.id.in_([row.id for row in rows]))
        .values(published_at=func.now())
    )
    return len(rows)
