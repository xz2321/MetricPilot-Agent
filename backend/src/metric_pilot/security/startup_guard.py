"""Startup security posture checker blocking weak secrets/passwords in production."""

from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings

logger = get_logger(__name__)

_WEAK_DEFAULT_PASSWORDS = frozenset({"admin123456", "admin", "password", "123456", "12345678"})


def check_security_posture(settings: Settings) -> list[str]:
    """Return human-readable warnings for insecure deployment configuration."""
    issues: list[str] = []

    jwt_secret = (getattr(settings, "jwt_secret_key", "") or "").strip()
    if len(jwt_secret) < 24:
        issues.append("JWT_SECRET_KEY 未配置或长度不足 24 位（生产环境必须使用高强度随机密钥）")

    app_secret = (getattr(settings, "app_secret_key", "") or "").strip()
    if len(app_secret) < 16:
        issues.append("APP_SECRET_KEY 未配置或长度不足 16 位（建议配置 Fernet 密钥）")

    admin_pwd = (getattr(settings, "default_admin_password", "") or "").strip()
    if admin_pwd.lower() in _WEAK_DEFAULT_PASSWORDS or len(admin_pwd) < 10:
        issues.append("DEFAULT_ADMIN_PASSWORD 仍为默认弱口令或长度不足 10 位")

    cors = (getattr(settings, "cors_allowed_origins", "") or "").strip()
    if not cors or "*" in cors:
        issues.append("CORS_ALLOWED_ORIGINS 未显式限制域名白名单或包含通配符 *")

    return issues


def enforce_production_security(settings: Settings) -> list[str]:
    """Raise RuntimeError in production when security invariants fail; warn otherwise."""
    issues = check_security_posture(settings)
    if not issues:
        return []
    env_name = (getattr(settings, "app_env", "") or "").strip().lower()
    if env_name == "production":
        joined = "；".join(issues)
        raise RuntimeError(f"生产环境安全校验未通过，已拒绝启动：{joined}")
    logger.warning("security_posture_advisory", app_env=env_name or "development", issues=issues)
    return issues
