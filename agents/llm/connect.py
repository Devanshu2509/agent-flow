import asyncio
from typing import TYPE_CHECKING

from redis.asyncio import Redis

from agents.llm.types import Request
from engine.config import Settings
from engine.events import Json

if TYPE_CHECKING:
    from agents.llm.gateway import Gateway


class LazyGateway:
    """The gateway as the engine sees it: JSON in, JSON out.

    The model SDKs take seconds to import. Workers that never call a model skip that, and
    loading in a thread keeps the lease heartbeat going for those that do."""

    def __init__(self, settings: Settings, redis: Redis) -> None:
        self.settings = settings
        self.redis = redis
        self.gateway: Gateway | None = None
        self.loading = asyncio.Lock()

    async def __call__(self, tenant_id: str, request: Json) -> Json:
        async with self.loading:
            if self.gateway is None:
                self.gateway = await asyncio.to_thread(self.load)
        reply = await self.gateway.complete(tenant_id, Request.model_validate(request))
        return reply.model_dump(mode="json")

    def load(self) -> "Gateway":
        from agents.llm.gateway import build_gateway

        return build_gateway(self.settings, self.redis)
