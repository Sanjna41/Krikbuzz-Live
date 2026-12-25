
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:55439/krikbuzz"
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    redis_url: SecretStr | None = None
    redis_channel: str = "krikbuzz:realtime:v1"
    simulator_database_url: SecretStr | None = None
    run_simulator_in_api: bool = False
    run_commentary_in_api: bool = False
    worker_retry_seconds: float = Field(default=5, ge=0.5, le=60)
    worker_shutdown_seconds: float = Field(default=30, ge=1, le=300)
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=5, ge=0, le=100)

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
