"""Administrator endpoints for user lifecycle, RBAC roles, and platform overview."""

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, or_, select, update

from metric_pilot.agents.llm import create_chat_model_from_config
from metric_pilot.agents.llm_runtime import (
    load_active_llm_pair,
    mask_api_key,
    reload_runtime_llms,
)
from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.cache.query_cache import query_cache
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    AdminAuditLogModel,
    DepartmentModel,
    KbAccessPolicyModel,
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    LlmConfigModel,
    McpServerModel,
    MessageModel,
    QueryAuditLogModel,
    SavedReportModel,
    SessionModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.observability.metrics import metrics_registry
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser, hash_password
from metric_pilot.security.crypto import build_secret_box
from metric_pilot.security.data_policy import (
    PolicyEnforcedQueryExecutor,
    apply_rls_to_sql,
    load_user_kb_policies,
)
from metric_pilot.security.sql_guard import validate_and_rewrite_sql, validate_identifier

admin_router = APIRouter(prefix="/api/admin", tags=["admin"])

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


class AdminCreateUserRequest(BaseModel):
    """Admin-initiated user creation payload."""

    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=64)
    role: Literal["admin", "user"] = "user"


class AdminUpdateUserRequest(BaseModel):
    """Admin update for display name, role, active status, or daily token quota."""

    display_name: str | None = Field(default=None, max_length=64)
    role: Literal["admin", "user"] | None = None
    is_active: bool | None = None
    daily_token_quota: int | None = Field(default=None, ge=0)
    clear_daily_token_quota: bool = False


class AdminResetPasswordRequest(BaseModel):
    """Admin password reset payload."""

    new_password: str = Field(..., min_length=6, max_length=128)


@admin_router.get("/overview")
async def get_admin_overview(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, int]:
    """Return global user, knowledge base, session, and report counts."""
    del admin
    async with db_manager.session() as session:
        total_users = int(
            await session.scalar(select(func.count()).select_from(UserModel)) or 0
        )
        active_users = int(
            await session.scalar(
                select(func.count()).select_from(UserModel).where(UserModel.is_active.is_(True))
            )
            or 0
        )
        admin_count = int(
            await session.scalar(
                select(func.count())
                .select_from(UserModel)
                .where(UserModel.role == "admin", UserModel.is_active.is_(True))
            )
            or 0
        )
        total_kbs = int(
            await session.scalar(select(func.count()).select_from(KnowledgeBaseModel)) or 0
        )
        public_kbs = int(
            await session.scalar(
                select(func.count())
                .select_from(KnowledgeBaseModel)
                .where(KnowledgeBaseModel.visibility == "public")
            )
            or 0
        )
        total_sessions = int(
            await session.scalar(select(func.count()).select_from(SessionModel)) or 0
        )
        total_saved_reports = int(
            await session.scalar(select(func.count()).select_from(SavedReportModel)) or 0
        )
        total_mcp_servers = int(
            await session.scalar(select(func.count()).select_from(McpServerModel)) or 0
        )
        public_mcp_servers = int(
            await session.scalar(
                select(func.count())
                .select_from(McpServerModel)
                .where(McpServerModel.visibility == "public")
            )
            or 0
        )
    return {
        "total_users": total_users,
        "active_users": active_users,
        "admin_count": admin_count,
        "total_kbs": total_kbs,
        "public_kbs": public_kbs,
        "private_kbs": max(0, total_kbs - public_kbs),
        "total_sessions": total_sessions,
        "total_saved_reports": total_saved_reports,
        "total_mcp_servers": total_mcp_servers,
        "public_mcp_servers": public_mcp_servers,
    }


@admin_router.get("/users")
async def list_admin_users(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> list[dict[str, Any]]:
    """List all users along with their owned KB, session, and saved report counts."""
    del admin
    async with db_manager.session() as session:
        users = (
            await session.execute(select(UserModel).order_by(UserModel.created_at))
        ).scalars().all()

        kb_counts = dict(
            (
                await session.execute(
                    select(KnowledgeBaseModel.owner_id, func.count())
                    .group_by(KnowledgeBaseModel.owner_id)
                )
            ).all()
        )
        sess_counts = dict(
            (
                await session.execute(
                    select(SessionModel.owner_id, func.count()).group_by(SessionModel.owner_id)
                )
            ).all()
        )
        rep_counts = dict(
            (
                await session.execute(
                    select(SavedReportModel.owner_id, func.count())
                    .group_by(SavedReportModel.owner_id)
                )
            ).all()
        )
        dept_map: dict[str, list[str]] = {}
        try:
            ud_rows = (await session.execute(select(UserDepartmentModel))).scalars().all()
            for ud in ud_rows:
                dept_map.setdefault(ud.user_id, []).append(ud.department_id)
        except Exception:
            dept_map = {}

    return [
        {
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name or u.username,
            "role": "admin" if u.role == "admin" else "user",
            "is_active": bool(u.is_active),
            "daily_token_quota": getattr(u, "daily_token_quota", None),
            "department_ids": dept_map.get(u.id, []),
            "kb_count": int(kb_counts.get(u.id, 0)),
            "session_count": int(sess_counts.get(u.id, 0)),
            "report_count": int(rep_counts.get(u.id, 0)),
            "created_at": u.created_at.isoformat(),
        }
        for u in users
    ]


@admin_router.post("/users", status_code=201)
async def create_admin_user(
    body: AdminCreateUserRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Create a new user or administrator account."""
    del admin
    username = body.username.strip()
    if not _USERNAME_RE.match(username):
        raise HTTPException(
            status_code=400,
            detail="用户名须为 3~32 位字母、数字、下划线、点或短横线",
        )
    async with db_manager.session() as session:
        existing = (
            await session.execute(select(UserModel).where(UserModel.username == username))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="该用户名已存在")

        user = UserModel(
            id=f"user_{uuid.uuid4().hex[:12]}",
            username=username,
            display_name=body.display_name.strip() or username,
            password_hash=hash_password(body.password),
            role=body.role,
            is_active=True,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": bool(user.is_active),
        "kb_count": 0,
        "session_count": 0,
        "report_count": 0,
        "created_at": user.created_at.isoformat(),
    }


@admin_router.patch("/users/{user_id}")
async def update_admin_user(
    user_id: str,
    body: AdminUpdateUserRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Update a user's display name, role, or enabled status with self/last-admin guards."""
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="用户不存在")

            if user.id == admin.id:
                if body.is_active is False:
                    raise HTTPException(status_code=400, detail="不能禁用当前登录的管理员账号")
                if body.role is not None and body.role != "admin":
                    raise HTTPException(status_code=400, detail="不能取消当前登录管理员的权限")

            demoting_or_disabling_admin = user.role == "admin" and user.is_active and (
                (body.role is not None and body.role != "admin") or (body.is_active is False)
            )
            if demoting_or_disabling_admin:
                active_admins = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(UserModel)
                        .where(UserModel.role == "admin", UserModel.is_active.is_(True))
                    )
                    or 0
                )
                if active_admins <= 1:
                    raise HTTPException(
                        status_code=400, detail="至少需要保留一个启用的管理员账号"
                    )

            if body.display_name is not None:
                user.display_name = body.display_name.strip() or user.username
            if body.role is not None:
                user.role = body.role
            if body.is_active is not None:
                user.is_active = body.is_active
            if body.clear_daily_token_quota:
                user.daily_token_quota = None
            elif body.daily_token_quota is not None:
                user.daily_token_quota = int(body.daily_token_quota)
            await record_admin_audit(
                session,
                actor=admin,
                action="user.update",
                target_type="user",
                target_id=user.id,
                detail={
                    "username": user.username,
                    "role": body.role,
                    "is_active": body.is_active,
                    "daily_token_quota": user.daily_token_quota,
                },
            )

        await session.refresh(user)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": "admin" if user.role == "admin" else "user",
        "is_active": bool(user.is_active),
        "daily_token_quota": getattr(user, "daily_token_quota", None),
    }


@admin_router.post("/users/{user_id}/reset-password")
async def reset_admin_user_password(
    user_id: str,
    body: AdminResetPasswordRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Reset any user's password as an administrator."""
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="用户不存在")
            user.password_hash = hash_password(body.new_password)
            user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
            await record_admin_audit(
                session,
                actor=admin,
                action="user.reset_password",
                target_type="user",
                target_id=user.id,
                detail={"username": user.username},
            )
    return {"status": "ok"}


@admin_router.get("/audit-logs")
async def list_audit_logs(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None, max_length=24),
    keyword: str | None = Query(default=None, max_length=128),
) -> dict[str, Any]:
    """Return global query usage statistics and filtered audit log entries."""
    del admin
    today_start = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    async with db_manager.session() as session:
        total_queries = int(
            await session.scalar(select(func.count()).select_from(QueryAuditLogModel)) or 0
        )
        today_queries = int(
            await session.scalar(
                select(func.count())
                .select_from(QueryAuditLogModel)
                .where(QueryAuditLogModel.created_at >= today_start)
            )
            or 0
        )
        error_count = int(
            await session.scalar(
                select(func.count())
                .select_from(QueryAuditLogModel)
                .where(QueryAuditLogModel.status == "error")
            )
            or 0
        )
        avg_elapsed_raw = await session.scalar(
            select(func.avg(QueryAuditLogModel.elapsed_ms))
        )
        avg_elapsed_ms = int(round(float(avg_elapsed_raw))) if avg_elapsed_raw else 0
        success_rate = (
            round(((total_queries - error_count) / total_queries) * 100, 1)
            if total_queries > 0
            else 100.0
        )

        today_tokens = int(
            await session.scalar(
                select(func.coalesce(func.sum(QueryAuditLogModel.total_tokens), 0))
                .where(QueryAuditLogModel.created_at >= today_start)
            )
            or 0
        )
        today_cost_raw = await session.scalar(
            select(func.coalesce(func.sum(QueryAuditLogModel.estimated_cost_cny), 0.0))
            .where(QueryAuditLogModel.created_at >= today_start)
        )
        today_cost_cny = round(float(today_cost_raw or 0.0), 4)

        stmt = select(QueryAuditLogModel).order_by(desc(QueryAuditLogModel.created_at))
        if status and status.strip() in {"ok", "error", "clarification"}:
            stmt = stmt.where(QueryAuditLogModel.status == status.strip())
        if keyword and keyword.strip():
            kw = f"%{keyword.strip()}%"
            stmt = stmt.where(
                or_(
                    QueryAuditLogModel.username.ilike(kw),
                    QueryAuditLogModel.query_text.ilike(kw),
                    QueryAuditLogModel.knowledge_base_id.ilike(kw),
                    QueryAuditLogModel.sql_preview.ilike(kw),
                )
            )
        rows = (await session.execute(stmt.limit(limit))).scalars().all()

    return {
        "stats": {
            "total_queries": total_queries,
            "today_queries": today_queries,
            "error_count": error_count,
            "avg_elapsed_ms": avg_elapsed_ms,
            "success_rate": success_rate,
            "today_tokens": today_tokens,
            "today_cost_cny": today_cost_cny,
        },
        "items": [
            {
                "id": r.id,
                "user_id": r.user_id,
                "username": r.username,
                "knowledge_base_id": r.knowledge_base_id,
                "session_id": r.session_id,
                "mode": r.mode,
                "query_text": r.query_text,
                "sql_count": r.sql_count,
                "sql_preview": r.sql_preview,
                "status": r.status,
                "error_message": r.error_message,
                "elapsed_ms": r.elapsed_ms,
                "prompt_tokens": int(getattr(r, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(r, "completion_tokens", 0) or 0),
                "total_tokens": int(getattr(r, "total_tokens", 0) or 0),
                "llm_calls": int(getattr(r, "llm_calls", 0) or 0),
                "estimated_cost_cny": round(float(getattr(r, "estimated_cost_cny", 0.0) or 0.0), 6),
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ],
    }


class BatchDeleteAuditLogsRequest(BaseModel):
    """Batch deletion payload containing selected audit log IDs."""

    ids: list[str] = Field(..., min_length=1, max_length=500)


@admin_router.post("/audit-logs/batch-delete")
async def batch_delete_audit_logs(
    body: BatchDeleteAuditLogsRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Delete selected query SQL audit log entries."""
    clean_ids = list(dict.fromkeys(i.strip() for i in body.ids if i and i.strip()))
    if not clean_ids:
        raise HTTPException(status_code=400, detail="请选择至少一条日志记录")
    async with db_manager.session() as session:
        async with session.begin():
            res = await session.execute(
                delete(QueryAuditLogModel).where(QueryAuditLogModel.id.in_(clean_ids))
            )
            deleted = int(getattr(res, "rowcount", 0) or 0)
            await record_admin_audit(
                session,
                actor=admin,
                action="audit_log.batch_delete",
                target_type="query_audit_log",
                target_id=f"{len(clean_ids)} items",
                detail={"requested": len(clean_ids), "deleted_count": deleted},
            )
    return {"status": "ok", "deleted_count": deleted}


@admin_router.delete("/audit-logs")
async def clear_audit_logs(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Delete all query SQL audit log entries."""
    async with db_manager.session() as session:
        async with session.begin():
            res = await session.execute(delete(QueryAuditLogModel))
            deleted = int(getattr(res, "rowcount", 0) or 0)
            await record_admin_audit(
                session,
                actor=admin,
                action="audit_log.clear",
                target_type="query_audit_log",
                target_id="all",
                detail={"deleted_count": deleted},
            )
    return {"status": "ok", "deleted_count": deleted}


@admin_router.get("/audit-logs/{log_id}")
async def get_audit_log_detail(
    log_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Return full SQL entries, token cost breakdown, and answer preview for an audit log."""
    del admin
    async with db_manager.session() as session:
        row = await session.get(QueryAuditLogModel, log_id)
        if row is None:
            raise HTTPException(status_code=404, detail="审计日志不存在")

        sql_entries: list[dict[str, str]] = []
        seen_sqls: set[str] = set()
        answer_text = ""
        cache_hit = False
        session_deleted = False

        if row.session_id:
            try:
                msgs = (
                    await session.execute(
                        select(MessageModel)
                        .where(MessageModel.session_id == row.session_id)
                        .order_by(MessageModel.created_at)
                    )
                ).scalars().all()
            except Exception:
                msgs = []

            if not msgs:
                session_deleted = True
            else:
                target_query = (row.query_text or "").strip()
                matched_assistant: MessageModel | None = None
                for idx, msg in enumerate(msgs):
                    if (
                        msg.role == "user"
                        and target_query
                        and (msg.content or "").strip() == target_query
                    ):
                        for nxt in msgs[idx + 1 :]:
                            if nxt.role == "assistant":
                                matched_assistant = nxt
                                break
                        if matched_assistant is not None:
                            break

                if matched_assistant is None and row.created_at is not None:
                    best_diff: float | None = None
                    row_ts = row.created_at
                    if row_ts.tzinfo is None:
                        row_ts = row_ts.replace(tzinfo=timezone.utc)
                    for msg in msgs:
                        if msg.role != "assistant" or msg.created_at is None:
                            continue
                        mts = msg.created_at
                        if mts.tzinfo is None:
                            mts = mts.replace(tzinfo=timezone.utc)
                        diff = abs((mts - row_ts).total_seconds())
                        if diff <= 180.0 and (best_diff is None or diff < best_diff):
                            best_diff = diff
                            matched_assistant = msg

                if matched_assistant is not None:
                    answer_text = str(matched_assistant.content or "")
                    payload = dict(matched_assistant.payload_json or {})
                    cache_hit = bool(payload.get("cache_hit"))
                    for i, s_item in enumerate(payload.get("sqls") or [], start=1):
                        if isinstance(s_item, dict):
                            s_text = str(s_item.get("sql") or "").strip()
                            s_title = str(s_item.get("sub_query") or s_item.get("explanation") or f"SQL #{i}").strip()
                        else:
                            s_text = str(s_item or "").strip()
                            s_title = f"SQL #{i}"
                        if s_text and s_text not in seen_sqls:
                            seen_sqls.add(s_text)
                            sql_entries.append({"title": s_title, "sql": s_text})
                    rep_obj = payload.get("report")
                    if isinstance(rep_obj, dict):
                        for sec in rep_obj.get("sections") or []:
                            if not isinstance(sec, dict):
                                continue
                            sec_sql = str(sec.get("sql") or "").strip()
                            if sec_sql and sec_sql not in seen_sqls:
                                seen_sqls.add(sec_sql)
                                sql_entries.append(
                                    {"title": str(sec.get("title") or "报表卡片"), "sql": sec_sql}
                                )
        else:
            session_deleted = True

        if not sql_entries and (row.sql_preview or "").strip():
            sql_entries.append({"title": "SQL 摘要", "sql": str(row.sql_preview).strip()})

    return {
        "id": row.id,
        "user_id": row.user_id,
        "username": row.username,
        "knowledge_base_id": row.knowledge_base_id,
        "session_id": row.session_id,
        "mode": row.mode,
        "query_text": row.query_text,
        "sql_count": row.sql_count,
        "sql_preview": row.sql_preview,
        "status": row.status,
        "error_message": row.error_message,
        "elapsed_ms": row.elapsed_ms,
        "prompt_tokens": int(getattr(row, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(row, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(row, "total_tokens", 0) or 0),
        "llm_calls": int(getattr(row, "llm_calls", 0) or 0),
        "estimated_cost_cny": round(float(getattr(row, "estimated_cost_cny", 0.0) or 0.0), 6),
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "sql_entries": sql_entries,
        "answer_text": answer_text,
        "cache_hit": cache_hit,
        "session_deleted": session_deleted,
    }


@admin_router.get("/observability")
async def get_observability_dashboard(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    days: int = Query(default=7, ge=1, le=30),
) -> dict[str, Any]:
    """Return token cost analytics, latency percentiles, quotas, and runtime metrics."""
    del admin
    now_utc = datetime.now(timezone.utc)
    today_date = now_utc.date()
    today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    since = today_start - timedelta(days=days - 1)

    async with db_manager.session() as session:
        logs = (
            await session.execute(
                select(QueryAuditLogModel)
                .where(QueryAuditLogModel.created_at >= since)
                .order_by(desc(QueryAuditLogModel.created_at))
            )
        ).scalars().all()
        users = (
            await session.execute(select(UserModel).order_by(UserModel.created_at))
        ).scalars().all()

    user_quotas: dict[str, int | None] = {
        u.id: getattr(u, "daily_token_quota", None) for u in users
    }
    user_names: dict[str, str] = {u.id: u.username for u in users}

    day_buckets: dict[str, dict[str, Any]] = {}
    for offset in range(days - 1, -1, -1):
        d_str = (today_date - timedelta(days=offset)).isoformat()
        day_buckets[d_str] = {
            "date": d_str,
            "queries": 0,
            "tokens": 0,
            "cost_cny": 0.0,
            "errors": 0,
        }

    today_tokens = 0
    today_cost = 0.0
    today_queries = 0
    period_tokens = 0
    period_cost = 0.0
    period_errors = 0
    elapsed_samples: list[int] = []

    by_user: dict[str, dict[str, Any]] = {}
    for u in users:
        by_user[u.id] = {
            "user_id": u.id,
            "username": u.username,
            "queries": 0,
            "today_tokens": 0,
            "period_tokens": 0,
            "estimated_cost_cny": 0.0,
            "daily_token_quota": user_quotas.get(u.id),
        }

    by_kb: dict[str, dict[str, Any]] = {}
    for r in logs:
        r_tokens = int(getattr(r, "total_tokens", 0) or 0)
        r_cost = float(getattr(r, "estimated_cost_cny", 0.0) or 0.0)
        r_elapsed = int(getattr(r, "elapsed_ms", 0) or 0)
        r_created = r.created_at
        if r_created is not None and r_created.tzinfo is None:
            r_created = r_created.replace(tzinfo=timezone.utc)
        d_str = r_created.astimezone(timezone.utc).date().isoformat() if r_created else today_date.isoformat()

        period_tokens += r_tokens
        period_cost += r_cost
        elapsed_samples.append(r_elapsed)
        if r.status == "error":
            period_errors += 1

        if d_str in day_buckets:
            day_buckets[d_str]["queries"] += 1
            day_buckets[d_str]["tokens"] += r_tokens
            day_buckets[d_str]["cost_cny"] = round(day_buckets[d_str]["cost_cny"] + r_cost, 6)
            if r.status == "error":
                day_buckets[d_str]["errors"] += 1

        is_today = r_created is not None and r_created >= today_start
        if is_today:
            today_queries += 1
            today_tokens += r_tokens
            today_cost += r_cost

        uid = r.user_id or "unknown"
        if uid not in by_user:
            by_user[uid] = {
                "user_id": uid,
                "username": r.username or user_names.get(uid, uid),
                "queries": 0,
                "today_tokens": 0,
                "period_tokens": 0,
                "estimated_cost_cny": 0.0,
                "daily_token_quota": user_quotas.get(uid),
            }
        u_entry = by_user[uid]
        u_entry["queries"] += 1
        u_entry["period_tokens"] += r_tokens
        u_entry["estimated_cost_cny"] = round(u_entry["estimated_cost_cny"] + r_cost, 6)
        if is_today:
            u_entry["today_tokens"] += r_tokens

        kb_id = r.knowledge_base_id or "unknown"
        kb_entry = by_kb.setdefault(
            kb_id,
            {
                "knowledge_base_id": kb_id,
                "queries": 0,
                "period_tokens": 0,
                "estimated_cost_cny": 0.0,
            },
        )
        kb_entry["queries"] += 1
        kb_entry["period_tokens"] += r_tokens
        kb_entry["estimated_cost_cny"] = round(kb_entry["estimated_cost_cny"] + r_cost, 6)

    def _pct(vals: list[int], pct: float) -> int:
        if not vals:
            return 0
        s = sorted(vals)
        idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
        return int(s[idx])

    period_queries = len(logs)
    top_users = sorted(
        by_user.values(), key=lambda x: (x["period_tokens"], x["queries"]), reverse=True
    )[:20]
    top_kbs = sorted(
        by_kb.values(), key=lambda x: (x["period_tokens"], x["queries"]), reverse=True
    )[:20]

    return {
        "summary": {
            "days": days,
            "today_tokens": today_tokens,
            "today_cost_cny": round(today_cost, 4),
            "period_tokens": period_tokens,
            "period_cost_cny": round(period_cost, 4),
            "today_queries": today_queries,
            "period_queries": period_queries,
            "p50_ms": _pct(elapsed_samples, 50),
            "p95_ms": _pct(elapsed_samples, 95),
            "error_rate": round((period_errors / period_queries) * 100, 1) if period_queries else 0.0,
            "default_daily_token_quota": int(getattr(settings, "default_daily_token_quota", 0) or 0),
            "slow_sql_threshold_ms": int(getattr(settings, "slow_sql_threshold_ms", 2000) or 2000),
            "metrics_protected": bool((getattr(settings, "metrics_api_key", "") or "").strip()),
        },
        "daily_trend": list(day_buckets.values()),
        "top_users": top_users,
        "top_kbs": top_kbs,
        "runtime": metrics_registry.snapshot(),
    }


class CreateDepartmentRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)


class AssignDepartmentsRequest(BaseModel):
    department_ids: list[str] = Field(default_factory=list)


class CreateAccessPolicyRequest(BaseModel):
    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    target_type: Literal["all_users", "role", "department", "user"] = "all_users"
    target_id: str = Field(default="", max_length=64)
    policy_type: Literal["rls", "mask"] = "rls"
    table_name: str = Field(default="", max_length=128)
    column_name: str = Field(..., min_length=1, max_length=128)
    allowed_values: list[str] = Field(default_factory=list)
    mask_strategy: Literal["phone", "email", "id_card", "redact", "hash"] = "redact"
    is_enabled: bool = True


class UpdateAccessPolicyRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    target_type: Literal["all_users", "role", "department", "user"] | None = None
    target_id: str | None = Field(default=None, max_length=64)
    table_name: str | None = Field(default=None, max_length=128)
    column_name: str | None = Field(default=None, min_length=1, max_length=128)
    allowed_values: list[str] | None = None
    mask_strategy: Literal["phone", "email", "id_card", "redact", "hash"] | None = None
    is_enabled: bool | None = None


def _serialize_policy(row: KbAccessPolicyModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "knowledge_base_id": row.knowledge_base_id,
        "name": row.name,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "policy_type": row.policy_type,
        "table_name": row.table_name,
        "column_name": row.column_name,
        "allowed_values": list(row.allowed_values_json or []),
        "mask_strategy": row.mask_strategy,
        "is_enabled": bool(row.is_enabled),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


@admin_router.get("/departments")
async def list_departments(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> list[dict[str, Any]]:
    """List departments with member and linked knowledge base counts."""
    del admin
    async with db_manager.session() as session:
        depts = (
            await session.execute(select(DepartmentModel).order_by(DepartmentModel.created_at))
        ).scalars().all()
        member_counts = dict(
            (
                await session.execute(
                    select(UserDepartmentModel.department_id, func.count()).group_by(
                        UserDepartmentModel.department_id
                    )
                )
            ).all()
        )
        kb_counts = dict(
            (
                await session.execute(
                    select(KnowledgeBaseDepartmentModel.department_id, func.count()).group_by(
                        KnowledgeBaseDepartmentModel.department_id
                    )
                )
            ).all()
        )
    return [
        {
            "id": d.id,
            "name": d.name,
            "description": d.description,
            "member_count": int(member_counts.get(d.id, 0)),
            "kb_count": int(kb_counts.get(d.id, 0)),
            "created_at": d.created_at.isoformat() if d.created_at else "",
        }
        for d in depts
    ]


@admin_router.post("/departments", status_code=201)
async def create_department(
    body: CreateDepartmentRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Create a new enterprise department group."""
    clean_name = body.name.strip()
    async with db_manager.session() as session:
        existing = (
            await session.execute(
                select(DepartmentModel).where(DepartmentModel.name == clean_name)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="该部门名称已存在")
        dept = DepartmentModel(
            id=f"dept_{uuid.uuid4().hex[:10]}",
            name=clean_name,
            description=body.description.strip(),
        )
        session.add(dept)
        await record_admin_audit(
            session,
            actor=admin,
            action="department.create",
            target_type="department",
            target_id=dept.id,
            detail={"name": clean_name},
        )
        await session.commit()
        await session.refresh(dept)
    return {
        "id": dept.id,
        "name": dept.name,
        "description": dept.description,
        "member_count": 0,
        "kb_count": 0,
        "created_at": dept.created_at.isoformat() if dept.created_at else "",
    }


@admin_router.delete("/departments/{dept_id}")
async def delete_department(
    dept_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete a department and cascade its user/KB bindings."""
    async with db_manager.session() as session:
        async with session.begin():
            dept = await session.get(DepartmentModel, dept_id)
            if dept is None:
                raise HTTPException(status_code=404, detail="部门不存在")
            dept_name = dept.name
            await session.delete(dept)
            await record_admin_audit(
                session,
                actor=admin,
                action="department.delete",
                target_type="department",
                target_id=dept_id,
                detail={"name": dept_name},
            )
    return {"status": "ok"}


@admin_router.put("/users/{user_id}/departments")
async def set_user_departments(
    user_id: str,
    body: AssignDepartmentsRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Replace the department memberships assigned to a user."""
    unique_ids = list(dict.fromkeys(d.strip() for d in body.department_ids if d and d.strip()))
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="用户不存在")
            await session.execute(
                delete(UserDepartmentModel).where(UserDepartmentModel.user_id == user_id)
            )
            for did in unique_ids:
                session.add(UserDepartmentModel(user_id=user_id, department_id=did))
            await record_admin_audit(
                session,
                actor=admin,
                action="user.set_departments",
                target_type="user",
                target_id=user_id,
                detail={"username": user.username, "department_ids": unique_ids},
            )
    return {"user_id": user_id, "department_ids": unique_ids}


@admin_router.get("/policies")
async def list_access_policies(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    knowledge_base_id: str | None = Query(default=None, max_length=64),
) -> list[dict[str, Any]]:
    """List RLS and sensitive-column masking policies."""
    del admin
    async with db_manager.session() as session:
        stmt = select(KbAccessPolicyModel).order_by(desc(KbAccessPolicyModel.created_at))
        if knowledge_base_id and knowledge_base_id.strip():
            stmt = stmt.where(KbAccessPolicyModel.knowledge_base_id == knowledge_base_id.strip())
        rows = (await session.execute(stmt)).scalars().all()
    return [_serialize_policy(r) for r in rows]


@admin_router.post("/policies", status_code=201)
async def create_access_policy(
    body: CreateAccessPolicyRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Create a validated RLS or column-masking policy on a knowledge base."""
    try:
        safe_col = validate_identifier(body.column_name.strip())
        safe_tbl = validate_identifier(body.table_name.strip()) if body.table_name.strip() else ""
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"表名或字段名非法：{exc}") from exc

    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, body.knowledge_base_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            row = KbAccessPolicyModel(
                id=f"pol_{uuid.uuid4().hex[:10]}",
                knowledge_base_id=body.knowledge_base_id,
                name=body.name.strip(),
                target_type=body.target_type,
                target_id=body.target_id.strip(),
                policy_type=body.policy_type,
                table_name=safe_tbl,
                column_name=safe_col,
                allowed_values_json=[v.strip() for v in body.allowed_values if v.strip()],
                mask_strategy=body.mask_strategy,
                is_enabled=body.is_enabled,
            )
            session.add(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="policy.create",
                target_type="policy",
                target_id=row.id,
                detail={
                    "knowledge_base_id": body.knowledge_base_id,
                    "policy_type": body.policy_type,
                    "table_name": safe_tbl,
                    "column_name": safe_col,
                },
            )
        await session.refresh(row)
    query_cache.invalidate_kb(body.knowledge_base_id)
    return _serialize_policy(row)


@admin_router.patch("/policies/{policy_id}")
async def update_access_policy(
    policy_id: str,
    body: UpdateAccessPolicyRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Update an existing RLS or masking policy."""
    try:
        safe_col = (
            validate_identifier(body.column_name.strip())
            if body.column_name is not None
            else None
        )
        safe_tbl = (
            validate_identifier(body.table_name.strip())
            if body.table_name is not None and body.table_name.strip()
            else ("" if body.table_name is not None else None)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"表名或字段名非法：{exc}") from exc

    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(KbAccessPolicyModel, policy_id)
            if row is None:
                raise HTTPException(status_code=404, detail="安全策略不存在")
            if body.name is not None:
                row.name = body.name.strip()
            if body.target_type is not None:
                row.target_type = body.target_type
            if body.target_id is not None:
                row.target_id = body.target_id.strip()
            if safe_tbl is not None:
                row.table_name = safe_tbl
            if safe_col is not None:
                row.column_name = safe_col
            if body.allowed_values is not None:
                row.allowed_values_json = [v.strip() for v in body.allowed_values if v.strip()]
            if body.mask_strategy is not None:
                row.mask_strategy = body.mask_strategy
            if body.is_enabled is not None:
                row.is_enabled = body.is_enabled
            await record_admin_audit(
                session,
                actor=admin,
                action="policy.toggle" if body.is_enabled is not None else "policy.update",
                target_type="policy",
                target_id=policy_id,
                detail={"knowledge_base_id": row.knowledge_base_id, "is_enabled": row.is_enabled},
            )
            kb_id = row.knowledge_base_id
        await session.refresh(row)
    query_cache.invalidate_kb(kb_id)
    return _serialize_policy(row)


@admin_router.delete("/policies/{policy_id}")
async def delete_access_policy(
    policy_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete an access security policy."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(KbAccessPolicyModel, policy_id)
            if row is None:
                raise HTTPException(status_code=404, detail="安全策略不存在")
            kb_id = row.knowledge_base_id
            pol_name = row.name
            await session.delete(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="policy.delete",
                target_type="policy",
                target_id=policy_id,
                detail={"knowledge_base_id": kb_id, "name": pol_name},
            )
    query_cache.invalidate_kb(kb_id)
    return {"status": "ok"}


class PolicyPreviewRequest(BaseModel):
    """Admin sandbox request to simulate RLS rewriting and masking for a user."""

    user_id: str = Field(..., min_length=1, max_length=64)
    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=4000)
    execute_sample: bool = True


@admin_router.get("/admin-audit-logs")
async def list_admin_audit_logs(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    q: str = Query(default="", max_length=128),
    action: str = Query(default="", max_length=64),
    limit: int = Query(default=80, ge=1, le=200),
) -> dict[str, Any]:
    """Return privileged administrator and security operation audit logs."""
    del admin
    async with db_manager.session() as session:
        stmt = select(AdminAuditLogModel).order_by(desc(AdminAuditLogModel.created_at))
        count_stmt = select(func.count()).select_from(AdminAuditLogModel)
        clean_action = action.strip()
        if clean_action:
            stmt = stmt.where(AdminAuditLogModel.action == clean_action)
            count_stmt = count_stmt.where(AdminAuditLogModel.action == clean_action)
        clean_q = q.strip()
        if clean_q:
            like = f"%{clean_q}%"
            cond = or_(
                AdminAuditLogModel.actor_username.ilike(like),
                AdminAuditLogModel.action.ilike(like),
                AdminAuditLogModel.target_type.ilike(like),
                AdminAuditLogModel.target_id.ilike(like),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        total = int(await session.scalar(count_stmt) or 0)
        rows = (await session.execute(stmt.limit(limit))).scalars().all()
    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "actor_id": r.actor_id,
                "actor_username": r.actor_username,
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "detail": dict(r.detail_json or {}),
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ],
    }


@admin_router.post("/admin-audit-logs/batch-delete")
async def batch_delete_admin_audit_logs(
    body: BatchDeleteAuditLogsRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Delete selected privileged admin operation audit log entries."""
    del admin
    clean_ids = list(dict.fromkeys(i.strip() for i in body.ids if i and i.strip()))
    if not clean_ids:
        raise HTTPException(status_code=400, detail="请选择至少一条日志记录")
    async with db_manager.session() as session:
        async with session.begin():
            res = await session.execute(
                delete(AdminAuditLogModel).where(AdminAuditLogModel.id.in_(clean_ids))
            )
            deleted = int(getattr(res, "rowcount", 0) or 0)
    return {"status": "ok", "deleted_count": deleted}


@admin_router.delete("/admin-audit-logs")
async def clear_admin_audit_logs(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Delete all privileged admin operation audit log entries."""
    del admin
    async with db_manager.session() as session:
        async with session.begin():
            res = await session.execute(delete(AdminAuditLogModel))
            deleted = int(getattr(res, "rowcount", 0) or 0)
    return {"status": "ok", "deleted_count": deleted}


@admin_router.post("/policies/preview")
async def preview_access_policy(
    body: PolicyPreviewRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Simulate KB access, sqlglot RLS rewriting, and masked sample rows for a chosen user."""
    del admin
    async with db_manager.session() as session:
        user = await session.get(UserModel, body.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="目标用户不存在")
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="目标知识库不存在")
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
        target_is_admin = user.role == "admin"
        has_access = can_access_kb(
            scope, user.id, target_is_admin, user_department_ids=dept_ids
        )
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            scope.id,
            user_id=user.id,
            is_admin=target_is_admin,
            user_department_ids=dept_ids,
        )

    dialect = (
        scope.dialect
        if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
        else "postgres"
    )
    try:
        validated = validate_and_rewrite_sql(
            body.sql,
            dialect=dialect,  # type: ignore[arg-type]
            allowed_tables=set(scope.allowed_tables),
            allowed_schema=scope.schema_name,
            max_rows=10,
        )
        rewritten_sql = apply_rls_to_sql(validated.sql, dialect=dialect, rules=rls_rules)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SQL 校验或改写失败：{exc}") from exc

    sample_columns: list[str] = []
    sample_rows: list[dict[str, Any]] = []
    execution_error: str | None = None
    if body.execute_sample and has_access:
        try:
            async with db_manager.session() as dw_session:
                executor: Any = PolicyEnforcedQueryExecutor(
                    resolve_query_executor(scope, dw_session, settings),
                    dialect=dialect,
                    rls_rules=rls_rules,
                    mask_rules=mask_rules,
                )
                exec_res = await executor.execute(
                    validated.sql, effective_limit=10, check_truncation=False
                )
                sample_columns = list(exec_res.get("columns") or [])
                sample_rows = list(exec_res.get("rows") or [])[:10]
        except Exception as exc:
            execution_error = str(exc)

    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name or user.username,
            "role": "admin" if target_is_admin else "user",
            "department_ids": dept_ids,
        },
        "knowledge_base_id": scope.id,
        "can_access_kb": has_access,
        "rls_rules": [
            {
                "table_name": r.table_name,
                "column_name": r.column_name,
                "allowed_values": list(r.allowed_values),
            }
            for r in rls_rules
        ],
        "mask_rules": [
            {
                "table_name": m.table_name,
                "column_name": m.column_name,
                "strategy": m.strategy,
            }
            for m in mask_rules
        ],
        "original_sql": body.sql,
        "validated_sql": validated.sql,
        "rewritten_sql": rewritten_sql,
        "sample_columns": sample_columns,
        "sample_rows": sample_rows,
        "execution_error": execution_error,
    }


class LlmConfigCreateRequest(BaseModel):
    """Create a runtime-editable OpenAI-compatible LLM provider configuration."""

    name: str = Field(..., min_length=1, max_length=128)
    provider: str = Field(default="openai_compatible", max_length=32)
    tier: Literal["strong", "fast"] = "strong"
    base_url: str = Field(..., min_length=1, max_length=512)
    model_name: str = Field(..., min_length=1, max_length=128)
    api_key: str = Field(default="", max_length=512)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    timeout_seconds: int = Field(default=60, ge=5, le=300)
    is_active: bool = False


class LlmConfigUpdateRequest(BaseModel):
    """Update an existing runtime LLM provider configuration."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    provider: str | None = Field(default=None, max_length=32)
    tier: Literal["strong", "fast"] | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    model_name: str | None = Field(default=None, min_length=1, max_length=128)
    api_key: str | None = Field(default=None, max_length=512)
    clear_api_key: bool = False
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    is_active: bool | None = None


class LlmConfigTestRequest(BaseModel):
    """Test connectivity against either a saved LLM config or inline form parameters."""

    config_id: str | None = Field(default=None, max_length=64)
    base_url: str = Field(default="", max_length=512)
    model_name: str = Field(default="", max_length=128)
    api_key: str = Field(default="", max_length=512)
    timeout_seconds: int = Field(default=20, ge=5, le=120)


def _validate_llm_base_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise HTTPException(status_code=400, detail="API Base URL 必须以 http:// 或 https:// 开头")
    return cleaned


def _serialize_llm_config(row: LlmConfigModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "tier": "fast" if row.tier == "fast" else "strong",
        "base_url": row.base_url,
        "model_name": row.model_name,
        "has_api_key": bool(row.api_key_encrypted),
        "api_key_preview": row.api_key_preview or "",
        "temperature": float(row.temperature or 0.0),
        "timeout_seconds": int(row.timeout_seconds or 60),
        "is_active": bool(row.is_active),
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


@admin_router.get("/llm-configs")
async def list_llm_configs(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """List saved LLM provider configs and show the currently active Strong/Fast models."""
    del admin
    async with db_manager.session() as session:
        rows = (
            await session.execute(
                select(LlmConfigModel).order_by(
                    desc(LlmConfigModel.is_active), desc(LlmConfigModel.updated_at)
                )
            )
        ).scalars().all()
    _, _, effective = await load_active_llm_pair(db_manager, settings)
    return {
        "effective": effective,
        "items": [_serialize_llm_config(r) for r in rows],
    }


@admin_router.post("/llm-configs/test")
async def test_llm_config(
    body: LlmConfigTestRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Perform a minimal one-turn connectivity probe against an OpenAI-compatible LLM endpoint."""
    import time

    del admin
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    base_url = body.base_url.strip()
    model_name = body.model_name.strip()
    api_key = body.api_key.strip()
    timeout_sec = max(5, min(60, int(body.timeout_seconds or 20)))

    if body.config_id:
        async with db_manager.session() as session:
            row = await session.get(LlmConfigModel, body.config_id)
            if row is None:
                raise HTTPException(status_code=404, detail="模型配置不存在")
            base_url = base_url or row.base_url
            model_name = model_name or row.model_name
            if not api_key and row.api_key_encrypted:
                api_key = secret_box.decrypt(row.api_key_encrypted)

    if not base_url or not model_name:
        raise HTTPException(status_code=400, detail="请填写 Base URL 和模型名称")
    safe_url = _validate_llm_base_url(base_url)

    started = time.perf_counter()
    try:
        client = create_chat_model_from_config(
            model_name=model_name,
            base_url=safe_url,
            api_key=api_key or "not-configured",
            temperature=0.0,
            timeout_seconds=timeout_sec,
            tier="fast",
            settings=settings,
        )
        resp = await client.ainvoke([HumanMessage(content="请仅回复 OK")])
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        reply = str(resp.content or "").strip()[:120]
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "model_name": model_name,
            "reply_preview": reply,
            "error": None,
        }
    except Exception as exc:
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model_name": model_name,
            "reply_preview": "",
            "error": str(exc)[:300],
        }


@admin_router.post("/llm-configs", status_code=201)
async def create_llm_config(
    request: Request,
    body: LlmConfigCreateRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Create a runtime LLM config with encrypted API key and optional immediate activation."""
    safe_url = _validate_llm_base_url(body.base_url)
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    raw_key = body.api_key.strip()
    enc_key = secret_box.encrypt(raw_key) if raw_key else None
    preview = mask_api_key(raw_key)

    async with db_manager.session() as session:
        async with session.begin():
            if body.is_active:
                await session.execute(
                    update(LlmConfigModel)
                    .where(LlmConfigModel.tier == body.tier)
                    .values(is_active=False)
                )
            row = LlmConfigModel(
                id=f"llm_{uuid.uuid4().hex[:10]}",
                name=body.name.strip(),
                provider=body.provider.strip() or "openai_compatible",
                tier=body.tier,
                base_url=safe_url,
                model_name=body.model_name.strip(),
                api_key_encrypted=enc_key,
                api_key_preview=preview,
                temperature=float(body.temperature),
                timeout_seconds=int(body.timeout_seconds),
                is_active=bool(body.is_active),
            )
            session.add(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="llm_config.create",
                target_type="llm_config",
                target_id=row.id,
                detail={
                    "name": row.name,
                    "tier": row.tier,
                    "model_name": row.model_name,
                    "is_active": row.is_active,
                },
            )
        await session.refresh(row)

    if body.is_active:
        try:
            await reload_runtime_llms(request.app, db_manager, settings)
        except Exception:
            pass
    return _serialize_llm_config(row)


@admin_router.patch("/llm-configs/{cfg_id}")
async def update_llm_config(
    cfg_id: str,
    request: Request,
    body: LlmConfigUpdateRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Update a saved LLM config and hot-reload runtime clients without restarting."""
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(LlmConfigModel, cfg_id)
            if row is None:
                raise HTTPException(status_code=404, detail="模型配置不存在")
            target_tier = body.tier or row.tier
            if body.is_active is True:
                await session.execute(
                    update(LlmConfigModel)
                    .where(LlmConfigModel.tier == target_tier, LlmConfigModel.id != cfg_id)
                    .values(is_active=False)
                )
            if body.name is not None:
                row.name = body.name.strip()
            if body.provider is not None:
                row.provider = body.provider.strip() or "openai_compatible"
            if body.tier is not None:
                row.tier = body.tier
            if body.base_url is not None:
                row.base_url = _validate_llm_base_url(body.base_url)
            if body.model_name is not None:
                row.model_name = body.model_name.strip()
            if body.clear_api_key:
                row.api_key_encrypted = None
                row.api_key_preview = ""
            elif body.api_key is not None and body.api_key.strip():
                raw_key = body.api_key.strip()
                row.api_key_encrypted = secret_box.encrypt(raw_key)
                row.api_key_preview = mask_api_key(raw_key)
            if body.temperature is not None:
                row.temperature = float(body.temperature)
            if body.timeout_seconds is not None:
                row.timeout_seconds = int(body.timeout_seconds)
            if body.is_active is not None:
                row.is_active = bool(body.is_active)
            await record_admin_audit(
                session,
                actor=admin,
                action="llm_config.update",
                target_type="llm_config",
                target_id=cfg_id,
                detail={
                    "name": row.name,
                    "tier": row.tier,
                    "model_name": row.model_name,
                    "is_active": row.is_active,
                },
            )
        await session.refresh(row)

    try:
        await reload_runtime_llms(request.app, db_manager, settings)
    except Exception:
        pass
    return _serialize_llm_config(row)


@admin_router.delete("/llm-configs/{cfg_id}")
async def delete_llm_config(
    cfg_id: str,
    request: Request,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, str]:
    """Delete a saved LLM config and reload runtime fallback clients if needed."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(LlmConfigModel, cfg_id)
            if row is None:
                raise HTTPException(status_code=404, detail="模型配置不存在")
            cfg_name = row.name
            await session.delete(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="llm_config.delete",
                target_type="llm_config",
                target_id=cfg_id,
                detail={"name": cfg_name},
            )
    try:
        await reload_runtime_llms(request.app, db_manager, settings)
    except Exception:
        pass
    return {"status": "ok"}
