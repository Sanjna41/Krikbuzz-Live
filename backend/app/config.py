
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
    gemini_daily_request_budget: int = Field(default=450, ge=1, le=500)
    gemini_commentary_daily_budget: int = Field(default=250, ge=0, le=500)
    gemini_ask_reserved_requests: int = Field(default=100, ge=0, le=500)
    gemini_requests_per_minute: int = Field(default=12, ge=1, le=15)
    gemini_summary_daily_budget: int = Field(default=5, ge=0, le=20)
    gemini_commentary_every_n_balls: int = Field(default=180, ge=1)
    gemini_backoff_base_seconds: int = Field(default=30, ge=1, le=3600)
    gemini_backoff_max_seconds: int = Field(default=3600, ge=1, le=86400)
    redis_url: SecretStr | None = None
    redis_channel: str = "krikbuzz:realtime:v1"
    simulator_database_url: SecretStr | None = None
    run_simulator_in_api: bool = False
    run_commentary_in_api: bool = False
    run_innings_summaries_in_api: bool = False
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
