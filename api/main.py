from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from api import errors
from api.routes import approvals, documents, health, runs, workflows
from engine.config import Settings, get_settings
from engine.connections import create_db_engine, create_redis, create_session_factory
from engine.workflow import Registry
from workflows import registry as our_workflows


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    app.state.db = create_db_engine(settings)
    app.state.sessions = create_session_factory(app.state.db)
    app.state.redis = create_redis(settings)
    try:
        yield
    finally:
        await app.state.redis.aclose()
        await app.state.db.dispose()


def create_app(settings: Settings | None = None, registry: Registry = our_workflows) -> FastAPI:
    app = FastAPI(title="AgentFlow", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings or get_settings()
    app.state.registry = registry
    errors.install(app)
    app.include_router(health.router)
    refusals: dict[int | str, dict[str, Any]] = {
        status: {"model": errors.ErrorOut} for status in (401, 404, 409, 422)
    }
    for routes in (workflows, runs, approvals, documents):
        app.include_router(routes.router, responses=refusals)
    return app


app = create_app()
