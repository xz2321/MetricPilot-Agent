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
    jwt_secret_key: str = ""
    jwt_expire_hours: int = 168
    default_admin_username: str = "admin"
    default_admin_password: str = "admin123456"
    auth_rate_window_seconds: int = 300
    auth_login_max_attempts: int = 10
    auth_register_max_attempts: int = 10
    cors_allowed_origins: str = ""
    mcp_server_api_key: str = ""
    chatops_feishu_verification_token: str = ""
    chatops_dingtalk_secret: str = ""
    chatops_feishu_reply_webhook: str = ""
    trust_proxy_headers: bool = False
    allow_private_external_db: bool = False
    subscription_poll_seconds: int = 30
    subscription_timezone: str = "Asia/Shanghai"
    public_base_url: str = ""
    subscription_attach_share_link: bool = True
    subscription_share_expire_days: int = 7
    subscription_share_hide_sql: bool = True
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_ssl: bool = True
    smtp_use_tls: bool = False
    database_url: str = (
        "postgresql+asyncpg://metricpilot:metricpilot123@localhost:5433/metricpilot"
    )

    llm_model: str = "deepseek-v4-pro"
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_temperature: float = 0.0
    llm_timeout_seconds: int = 60
    llm_fast_model: str = ""
    llm_fast_base_url: str = ""
    llm_fast_api_key: str = ""
    llm_fast_timeout_seconds: int = 45
    llm_input_price_per_1m: float = 2.0
    llm_output_price_per_1m: float = 8.0
    llm_fast_input_price_per_1m: float = 1.0
    llm_fast_output_price_per_1m: float = 2.0
    default_daily_token_quota: int = 0
    slow_sql_threshold_ms: int = 2000
    metrics_api_key: str = ""
    sso_oidc_enabled: bool = False
    sso_oidc_provider_name: str = "企业 SSO"
    sso_oidc_client_id: str = ""
    sso_oidc_client_secret: str = ""
    sso_oidc_authorize_url: str = ""
    sso_oidc_token_url: str = ""
    sso_oidc_userinfo_url: str = ""
    sso_oidc_redirect_uri: str = ""
    sso_oidc_scope: str = "openid profile email"
    sso_frontend_redirect_url: str = "http://localhost:5173/"
    redis_url: str = ""
    run_embedded_workers: bool = True
    query_cache_ttl_seconds: int = 300
    query_cache_max_entries: int = 256
    webhook_max_retries: int = 3
    webhook_retry_base_seconds: float = 1.0
    schema_drift_check_hours: int = 24
    schema_drift_webhook_url: str = ""
    upload_retention_hours: int = 72
    python_sandbox_enabled: bool = True
    python_sandbox_timeout_seconds: int = 8
    otel_enabled: bool = True
    otel_service_name: str = "metric-pilot"
    otel_exporter_otlp_endpoint: str = ""
    otel_exporter_otlp_headers: str = ""

    @property
    def effective_fast_llm_model(self) -> str:
        """Return explicit fast model if configured, otherwise inherit llm_model."""
        return (self.llm_fast_model or "").strip() or self.llm_model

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
