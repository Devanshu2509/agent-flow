from fastapi.testclient import TestClient
from pydantic import PostgresDsn, RedisDsn

from api.main import create_app
from engine.config import Settings


def test_readyz_is_ready_with_real_dependencies(database_url: str, redis_url: str) -> None:
    settings = Settings(
        env="test", database_url=PostgresDsn(database_url), redis_url=RedisDsn(redis_url)
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}
