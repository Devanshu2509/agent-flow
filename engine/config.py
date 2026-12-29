from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENTFLOW_", env_file=".env", extra="ignore")

    env: Literal["local", "test", "prod"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: PostgresDsn = PostgresDsn(
        "postgresql+asyncpg://agentflow:agentflow@localhost:5433/agentflow"
    )
    redis_url: RedisDsn = RedisDsn("redis://localhost:6379/0")
    readiness_timeout_seconds: float = 2.0
    lease_seconds: float = 30.0
    heartbeat_seconds: float = 10.0
    claim_idle_seconds: float = 60.0
    claim_every_seconds: float = 15.0
    reaper_interval_seconds: float = 15.0
    stuck_after_seconds: float = 300.0

    # Real models cost money, so they have to be asked for.
    llm: Literal["scripted", "live"] = "scripted"
    anthropic_model: str = "claude-opus-5-6"
    openai_model: str = "gpt-6.2-sol"
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    llm_requests_per_minute: float = Field(default=60.0, gt=0)
    llm_burst: int = Field(default=10, ge=1)
    llm_max_wait_seconds: float = 60.0
    embeddings: Literal["words", "openai"] = "words"
    http_allowed_hosts: list[str] = []

    # Which tenant each API key belongs to. With none, the API refuses everything but health.
    api_keys: dict[str, str] = Field(default={}, repr=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()
