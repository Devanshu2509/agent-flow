import asyncio
import logging
from collections.abc import Awaitable
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from engine.connections import ping_postgres, ping_redis

log = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

CheckStatus = Literal["ok", "down"]


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckStatus]


@router.get("/healthz")
async def healthz() -> Health:
    return Health()


@router.get("/readyz")
async def readyz(request: Request, response: Response) -> Readiness:
    state = request.app.state
    timeout = state.settings.readiness_timeout_seconds
    postgres, redis = await asyncio.gather(
        check("postgres", asyncio.wait_for(ping_postgres(state.db), timeout)),
        check("redis", asyncio.wait_for(ping_redis(state.redis), timeout)),
    )
    checks = {"postgres": postgres, "redis": redis}
    ready = all(value == "ok" for value in checks.values())
    if not ready:
        response.status_code = 503
    return Readiness(status="ready" if ready else "not_ready", checks=checks)


async def check(name: str, ping: Awaitable[None]) -> CheckStatus:
    try:
        await ping
    except Exception as error:
        log.warning("readiness check failed for %s: %r", name, error)
        return "down"
    return "ok"
