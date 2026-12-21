from functools import lru_cache
from typing import Literal

from pydantic import PostgresDsn, RedisDsn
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
