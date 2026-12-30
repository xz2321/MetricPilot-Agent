"""FastAPI dependency providers for database sessions, retrieval, execution, and agents."""

import hashlib
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.agents.orchestrator import SqlRunnerFn
from metric_pilot.config.settings import Settings, get_settings
from metric_pilot.datasources.external_db import ExternalDbConnector
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import ApiKeyModel, UserDepartmentModel, UserModel
from metric_pilot.db.repositories import MetadataRepository, QueryExecutor
from metric_pilot.ingestion.job_runner import IngestionJobRunner
from metric_pilot.mcp.client import McpClientManager
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.retrieval.retriever import HybridRetriever, PgHybridRetriever
from metric_pilot.security.auth import CurrentUser, decode_access_token, token_blacklist


def get_app_settings() -> Settings:
    return get_settings()


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db_manager


def get_embedding_provider(request: Request) -> EmbeddingProvider:
    return request.app.state.embedding_provider


def get_llm(request: Request) -> BaseChatModel:
    return request.app.state.llm


def get_fast_llm(request: Request) -> BaseChatModel:
    if (
        get_llm in request.app.dependency_overrides
        and get_fast_llm not in request.app.dependency_overrides
    ):
        override = request.app.dependency_overrides[get_llm]
        return override()
    return getattr(request.app.state, "fast_llm", None) or request.app.state.llm


def get_orchestrator_graph(request: Request) -> Any:
    return request.app.state.orchestrator_graph


def get_mcp_client(request: Request) -> McpClientManager:
    return request.app.state.mcp_client


def get_sql_runner(request: Request) -> SqlRunnerFn:
    return request.app.state.sql_runner


def get_job_runner(request: Request) -> IngestionJobRunner:
    return request.app.state.job_runner


def get_external_db_connector(request: Request) -> ExternalDbConnector:
    return request.app.state.external_db_connector


async def get_meta_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncIterator[AsyncSession]:
    async with db_manager.session() as session:
        yield session


async def get_dw_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncIterator[AsyncSession]:
    async with db_manager.session() as session:
        yield session


def get_metadata_repository(
    session: Annotated[AsyncSession, Depends(get_meta_session)],
) -> MetadataRepository:
    return MetadataRepository(session)


def get_query_executor(
    session: Annotated[AsyncSession, Depends(get_dw_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> QueryExecutor:
    return QueryExecutor(session, schema_name="dw", timeout_ms=settings.sql_timeout_ms)


def get_retriever(
    session: Annotated[AsyncSession, Depends(get_meta_session)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> HybridRetriever:
    return PgHybridRetriever(session, embedding_provider)


async def get_current_user(
    request: Request,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> CurrentUser:
    """Validate Bearer JWT or mp_sk_... API key and resolve active user from PostgreSQL."""
    api_key_header = (request.headers.get("X-API-Key") or "").strip()
    auth_header = (request.headers.get("Authorization") or "").strip()
    bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    raw_api_key = (
        api_key_header
        if api_key_header.startswith("mp_sk_")
        else (bearer_token if bearer_token.startswith("mp_sk_") else "")
    )

    if raw_api_key:
        key_hash = hashlib.sha256(raw_api_key.encode("utf-8")).hexdigest()
        async with db_manager.session() as session:
            async with session.begin():
                ak = (
                    await session.execute(
                        select(ApiKeyModel).where(
                            ApiKeyModel.key_hash == key_hash,
                            ApiKeyModel.is_active.is_(True),
                        )
                    )
                ).scalar_one_or_none()
                if ak is None:
                    raise HTTPException(status_code=401, detail="API Key 无效或已吊销")
                if ak.expires_at is not None and ak.expires_at < datetime.now(timezone.utc):
                    raise HTTPException(status_code=401, detail="API Key 已过期")
                user = await session.get(UserModel, ak.user_id)
                if user is None:
                    raise HTTPException(status_code=401, detail="API Key 关联账号不存在")
                if not user.is_active:
                    raise HTTPException(status_code=403, detail="该账号已被管理员禁用")
                ak.last_used_at = datetime.now(timezone.utc)
                ak.request_count = int(ak.request_count or 0) + 1
                role_val = "admin" if user.role == "admin" else "user"
                dept_ids: list[str] = []
                try:
                    dept_ids = list(
                        (
                            await session.execute(
                                select(UserDepartmentModel.department_id).where(
                                    UserDepartmentModel.user_id == user.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                except Exception:
                    dept_ids = []
                return CurrentUser(
                    id=user.id,
                    username=user.username,
                    display_name=user.display_name or user.username,
                    role=role_val,  # type: ignore[arg-type]
                    is_active=bool(user.is_active),
                    department_ids=dept_ids,
                    auth_via="api_key",
                    api_key_scopes=list(ak.scopes or []),
                )

    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="未登录或登录已过期，请重新登录")
    token = bearer_token
    if not token:
        raise HTTPException(status_code=401, detail="未登录或登录已过期，请重新登录")

    try:
        payload = decode_access_token(token, settings)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="登录凭证无效或已过期，请重新登录") from exc

    jti = str(payload.get("jti") or "")
    if jti and token_blacklist.is_revoked(jti):
        raise HTTPException(status_code=401, detail="登录凭证已注销，请重新登录")

    user_id = str(payload.get("sub") or "")
    async with db_manager.session() as session:
        user = await session.get(UserModel, user_id)
        if user is None:
            raise HTTPException(status_code=401, detail="账号不存在或已失效，请重新登录")
        if not user.is_active:
            raise HTTPException(status_code=403, detail="该账号已被管理员禁用")
        token_tv = payload.get("tv")
        current_tv = int(getattr(user, "token_version", 1) or 1)
        if token_tv is not None and int(token_tv) != current_tv:
            raise HTTPException(status_code=401, detail="密码已变更，请重新登录")
        role_val = "admin" if user.role == "admin" else "user"
        dept_ids: list[str] = []
        try:
            dept_ids = list(
                (
                    await session.execute(
                        select(UserDepartmentModel.department_id).where(
                            UserDepartmentModel.user_id == user.id
                        )
                    )
                )
                .scalars()
                .all()
            )
        except Exception:
            dept_ids = []
        return CurrentUser(
            id=user.id,
            username=user.username,
            display_name=user.display_name or user.username,
            role=role_val,  # type: ignore[arg-type]
            is_active=bool(user.is_active),
            department_ids=dept_ids,
        )


def require_admin(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> CurrentUser:
    """Reject non-admin users and API keys without explicit admin scope."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="仅管理员可执行此操作")
    if current_user.auth_via == "api_key" and not current_user.has_scope("admin"):
        raise HTTPException(status_code=403, detail="当前 API Key 缺少 admin 权限范围，禁止访问管理接口")
    return current_user
