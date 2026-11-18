import pytest
from fastapi.testclient import TestClient
from pydantic import PostgresDsn, RedisDsn

from api.main import create_app
from engine.config import Settings


def unreachable_settings() -> Settings:
    return Settings(
        env="test",
        database_url=PostgresDsn("postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"),
        redis_url=RedisDsn("redis://127.0.0.1:1/0"),
        readiness_timeout_seconds=0.5,
    )


def test_healthz_does_not_touch_dependencies() -> None:
    with TestClient(create_app(unreachable_settings())) as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_returns_503_when_dependencies_are_down() -> None:
    with TestClient(create_app(unreachable_settings())) as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"postgres": "down", "redis": "down"},
    }


def test_settings_read_prefixed_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_REDIS_URL", "redis://cache.internal:6380/2")
    monkeypatch.setenv("AGENTFLOW_LOG_LEVEL", "DEBUG")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert str(settings.redis_url) == "redis://cache.internal:6380/2"
    assert settings.log_level == "DEBUG"
