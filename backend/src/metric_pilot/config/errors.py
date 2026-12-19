"""Unified error classification for fatal LLM API errors and external database failures."""

import re
from collections.abc import Iterator
from typing import Any

_CREDENTIAL_URI_RE = re.compile(r"://([^:/@\s]+):([^@\s]+)@")


class LlmFatalApiError(RuntimeError):
    """Non-recoverable LLM API error that should fail fast with an explicit user message."""

    def __init__(self, status_code: int, code: str, user_message: str) -> None:
        super().__init__(user_message)
        self.status_code = status_code
        self.code = code
        self.user_message = user_message


class ExternalDbFriendlyError(RuntimeError):
    """External database error mapped to a sanitized, user-friendly Chinese message."""

    def __init__(
        self,
        category: str,
        user_message: str,
        *,
        is_connection_error: bool,
    ) -> None:
        super().__init__(user_message)
        self.category = category
        self.user_message = user_message
        self.is_connection_error = is_connection_error


def _iter_exception_chain(exc: BaseException, max_depth: int = 4) -> Iterator[BaseException]:
    seen: set[int] = set()
    cur: BaseException | None = exc
    depth = 0
    while cur is not None and id(cur) not in seen and depth < max_depth:
        seen.add(id(cur))
        yield cur
        depth += 1
        orig: Any = getattr(cur, "orig", None)
        if isinstance(orig, BaseException) and id(orig) not in seen:
            yield orig
            seen.add(id(orig))
        cur = cur.__cause__ or cur.__context__


def classify_llm_api_error(exc: BaseException) -> LlmFatalApiError | None:
    """Return a structured LlmFatalApiError for HTTP 401/402/403/429 errors, else None."""
    if isinstance(exc, LlmFatalApiError):
        return exc

    for item in _iter_exception_chain(exc):
        status_code = getattr(item, "status_code", None)
        if status_code is None:
            resp = getattr(item, "response", None)
            status_code = getattr(resp, "status_code", None)
        cls_name = type(item).__name__.lower()
        msg_l = str(item).lower()

        if status_code == 402 or any(
            k in msg_l for k in ("insufficient balance", "insufficient_quota", "payment required")
        ):
            return LlmFatalApiError(
                402,
                "insufficient_balance",
                "大模型 API 账户余额不足（HTTP 402），已中止本次分析。请为当前模型账户充值或在 .env 中更换可用的 API Key 后重试。",
            )
        if status_code == 401 or "authenticationerror" in cls_name or any(
            k in msg_l for k in ("invalid_api_key", "incorrect api key", "unauthorized")
        ):
            return LlmFatalApiError(
                401,
                "auth_failed",
                "大模型 API 密钥无效或认证失败（HTTP 401），已中止本次分析。请检查 .env 中的 LLM_API_KEY / LLM_FAST_API_KEY 配置后重试。",
            )
        if status_code == 403 or "permissiondenied" in cls_name:
            return LlmFatalApiError(
                403,
                "permission_denied",
                "大模型 API 无访问权限（HTTP 403），已中止本次分析。请检查当前账号是否开通对应模型权限。",
            )
        if status_code == 429 or "ratelimiterror" in cls_name or any(
            k in msg_l for k in ("rate limit", "too many requests")
        ):
            return LlmFatalApiError(
                429,
                "rate_limited",
                "大模型 API 触发频率限流（HTTP 429），已中止本次分析。请稍候片刻后重试，或降低并发请求量。",
            )

    return None


def reraise_if_fatal_llm_error(exc: BaseException) -> None:
    """Re-raise immediately as LlmFatalApiError when exc represents HTTP 401/402/403/429."""
    if isinstance(exc, LlmFatalApiError):
        raise exc
    fatal = classify_llm_api_error(exc)
    if fatal is not None:
        raise fatal from exc


def sanitize_db_error_text(raw: str) -> str:
    """Redact credentials from DB URIs and bound raw error message length."""
    cleaned = _CREDENTIAL_URI_RE.sub(r"://\1:***@", raw or "")
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) > 240:
        return cleaned[:240] + "…"
    return cleaned


def classify_external_db_error(
    exc: BaseException,
    *,
    dialect: str = "",
    operation: str = "",
) -> ExternalDbFriendlyError:
    """Classify an external PostgreSQL/MySQL error into a user-friendly Chinese message."""
    del dialect
    if isinstance(exc, ExternalDbFriendlyError):
        return exc

    for item in _iter_exception_chain(exc):
        msg_l = str(item).lower()

        if any(
            k in msg_l
            for k in (
                "statement timeout",
                "querycanceled",
                "canceling statement due to statement timeout",
                "max_execution_time",
                "execution time exceeded",
                "3024",
            )
        ):
            return ExternalDbFriendlyError(
                "query_timeout",
                "外部数据库查询执行超时（超过只读超时上限），建议缩小时间范围或减少聚合维度后重试。",
                is_connection_error=True,
            )

        if isinstance(item, TimeoutError) or any(
            k in msg_l for k in ("timed out", "connecttimeout", "connection timed out")
        ):
            return ExternalDbFriendlyError(
                "connect_timeout",
                "连接外部数据库超时，请检查主机地址、端口、防火墙或 IP 白名单是否放行。",
                is_connection_error=True,
            )

        if any(
            k in msg_l
            for k in (
                "password authentication failed",
                "access denied for user",
                "1045",
                "28p01",
                "28000",
            )
        ):
            return ExternalDbFriendlyError(
                "auth_failed",
                "外部数据库认证失败（用户名或密码错误，或当前 IP 未获授权访问），请核对连接凭据与账号白名单。",
                is_connection_error=True,
            )

        if isinstance(item, ConnectionRefusedError) or any(
            k in msg_l
            for k in (
                "connection refused",
                "econnrefused",
                "getaddrinfo failed",
                "name or service not known",
                "can't connect to mysql server",
                "2003",
                "2005",
                "could not translate host name",
                "network is unreachable",
            )
        ):
            return ExternalDbFriendlyError(
                "host_unreachable",
                "无法连接到外部数据库服务器（主机不可达或端口被拒绝），请确认数据库服务已启动且网络连通。",
                is_connection_error=True,
            )

        if any(
            k in msg_l
            for k in ("unknown database", "1049", "3d000", "invalid_catalog_name")
        ) or ("does not exist" in msg_l and ("database" in msg_l or "schema" in msg_l)):
            return ExternalDbFriendlyError(
                "db_not_found",
                "目标外部数据库或 Schema 不存在，请核对数据库名称与 Schema 配置。",
                is_connection_error=True,
            )

        if any(
            k in msg_l
            for k in ("permission denied", "command denied", "1142", "42501")
        ):
            return ExternalDbFriendlyError(
                "permission_denied",
                "外部数据库账号权限不足（无法读取目标表或元数据），请为该只读账号授予对应的 SELECT 权限。",
                is_connection_error=True,
            )

        if any(k in msg_l for k in ("ssl", "certificate verify failed", "tls")):
            return ExternalDbFriendlyError(
                "ssl_error",
                "外部数据库 SSL/TLS 握手失败，请检查数据库加密连接配置。",
                is_connection_error=True,
            )

    prefix = f"{operation}失败：" if operation else ""
    return ExternalDbFriendlyError(
        "sql_or_other",
        f"{prefix}{sanitize_db_error_text(str(exc))}",
        is_connection_error=False,
    )


def format_external_db_error(
    exc: BaseException,
    *,
    dialect: str = "",
    operation: str = "",
) -> str:
    """Format an external database exception as a sanitized Chinese message."""
    return classify_external_db_error(exc, dialect=dialect, operation=operation).user_message


def is_external_db_connection_error(exc: BaseException) -> bool:
    """Return True when exc represents a connectivity/auth/timeout/permission failure."""
    return classify_external_db_error(exc).is_connection_error
