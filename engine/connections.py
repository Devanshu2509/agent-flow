from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from engine.config import Settings

SessionFactory = async_sessionmaker[AsyncSession]


def create_db_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(str(settings.database_url), pool_pre_ping=True)


def create_session_factory(db: AsyncEngine) -> SessionFactory:
    return async_sessionmaker(db, expire_on_commit=False)


def create_redis(settings: Settings) -> Redis:
    return Redis.from_url(str(settings.redis_url), decode_responses=True)


async def ping_postgres(db: AsyncEngine) -> None:
    async with db.connect() as conn:
        await conn.execute(text("select 1"))


async def ping_redis(redis: Redis) -> None:
    await redis.ping()
