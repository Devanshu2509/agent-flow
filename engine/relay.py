import asyncio
import contextlib
import logging

from redis.asyncio import Redis

from engine.config import get_settings
from engine.connections import (
    SessionFactory,
    create_db_engine,
    create_redis,
    create_session_factory,
)
from engine.outbox import publish_pending

log = logging.getLogger(__name__)


async def run_relay(
    sessions: SessionFactory,
    redis: Redis,
    stop: asyncio.Event,
    *,
    batch_size: int = 100,
    idle_seconds: float = 0.2,
    max_backoff_seconds: float = 5.0,
) -> None:
    failures = 0
    while not stop.is_set():
        try:
            async with sessions() as session, session.begin():
                published = await publish_pending(session, redis, batch_size)
        except Exception:
            failures += 1
            delay = min(max_backoff_seconds, idle_seconds * 2**failures)
            log.exception("outbox relay failed, retrying in %.1fs", delay)
            await wait_or_stop(stop, delay)
            continue

        failures = 0
        if published:
            log.debug("published %d outbox messages", published)
        else:
            await wait_or_stop(stop, idle_seconds)


async def wait_or_stop(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    db = create_db_engine(settings)
    redis = create_redis(settings)
    stop = asyncio.Event()
    log.info("outbox relay started")
    try:
        await run_relay(create_session_factory(db), redis, stop)
    finally:
        await redis.aclose()
        await db.dispose()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
