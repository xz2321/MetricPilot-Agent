"""Administrator router shell: platform overview, user lifecycle, observability, and sub-routers."""

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.api.routers.admin_access import admin_access_router
from metric_pilot.api.routers.admin_audit import admin_audit_router
from metric_pilot.api.routers.admin_llm import admin_llm_router
from metric_pilot.cache.query_cache import query_cache
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    KnowledgeBaseModel,
    McpServerModel,
    QueryAuditLogModel,
    SavedReportModel,
    SessionModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.observability.metrics import metrics_registry
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser, hash_password

admin_router = APIRouter(prefix="/api/admin", tags=["admin"])
admin_router.include_router(admin_audit_router)
admin_router.include_router(admin_access_router)
admin_router.include_router(admin_llm_router)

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
        "cache": query_cache.stats(),
    }


class AdminClearCacheRequest(BaseModel):
    """Admin request to manually clear query result cache."""

    knowledge_base_id: str | None = Field(default=None, max_length=64)


@admin_router.post("/cache/clear")
async def clear_admin_query_cache(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    body: AdminClearCacheRequest | None = None,
) -> dict[str, Any]:
    """Manually invalidate query result cache globally or for a single knowledge base."""
    target_kb = (body.knowledge_base_id or "").strip() if body else ""

    async with db_manager.session() as session:
        async with session.begin():
            if target_kb:
                kb_row = await session.get(KnowledgeBaseModel, target_kb)
                if kb_row is None:
                    raise HTTPException(status_code=404, detail="知识库不存在")
                cleared = query_cache.invalidate_kb(target_kb)
                await record_admin_audit(
                    session,
                    actor=admin,
                    action="cache.clear",
                    target_type="knowledge_base",
                    target_id=target_kb,
                    detail={
                        "scope": "kb",
                        "knowledge_base_name": kb_row.name,
                        "cleared_memory_entries": cleared,
                    },
                )
            else:
                kb_ids = list(
                    (await session.execute(select(KnowledgeBaseModel.id))).scalars().all()
                )
                cleared = query_cache.invalidate_all(kb_ids)
                await record_admin_audit(
                    session,
                    actor=admin,
                    action="cache.clear",
                    target_type="query_cache",
                    target_id="all",
                    detail={
                        "scope": "all",
                        "kb_count": len(kb_ids),
                        "cleared_memory_entries": cleared,
                    },
                )

    return {
        "status": "ok",
        "scope": "kb" if target_kb else "all",
        "knowledge_base_id": target_kb or None,
        "cleared_memory_entries": cleared,
        "cache": query_cache.stats(),
    }


