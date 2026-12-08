"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[4] / ".env"


class Settings(BaseSettings):
    """Central runtime configuration for MetricPilot."""

    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_ENV), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_secret_key: str = ""
    database_url: str = (
        "postgresql+asyncpg://metricpilot:metricpilot123@localhost:5433/metricpilot"
    )

    llm_model: str = "deepseek-v4-pro"
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_temperature: float = 0.0
    llm_timeout_seconds: int = 60

    embedding_provider: Literal["tei", "openai_compatible", "deterministic"] = "tei"
    embedding_base_url: str = "http://localhost:8081"
    embedding_model: str = "BAAI/bge-large-zh-v1.5"
    embedding_api_key: str = ""
    embedding_dim: int = 1024

    sql_max_rows: int = 1000
    sql_timeout_ms: int = 15000
    max_sql_retries: int = 2


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
