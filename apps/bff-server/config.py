from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parent / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or local .env file."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    postgres_dsn: str = ""
    mongo_uri: str = ""
    mongo_db: str = "stockpulse"
    redis_url: str = "redis://localhost:6379/0"
    rabbitmq_url: str = ""
    groq_api_key: str = ""
    bff_internal_url: str = "http://localhost:8000"
    news_sim_enabled: bool = True
    news_sim_interval_seconds: float = 45.0
    auto_seed_on_startup: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
