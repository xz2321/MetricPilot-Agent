"""Administrator endpoints for user lifecycle, RBAC roles, and platform overview."""

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, or_, select

from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    DepartmentModel,
    KbAccessPolicyModel,
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    McpServerModel,
    QueryAuditLogModel,
    SavedReportModel,
    SessionModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.observability.metrics import metrics_registry
from metric_pilot.security.auth import CurrentUser, hash_password
from metric_pilot.security.sql_guard import validate_identifier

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
    del admin
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="用户不存在")
            user.password_hash = hash_password(body.new_password)
            user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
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
    del admin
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
    del admin
    async with db_manager.session() as session:
        async with session.begin():
            dept = await session.get(DepartmentModel, dept_id)
            if dept is None:
                raise HTTPException(status_code=404, detail="部门不存在")
            await session.delete(dept)
    return {"status": "ok"}


@admin_router.put("/users/{user_id}/departments")
async def set_user_departments(
    user_id: str,
    body: AssignDepartmentsRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Replace the department memberships assigned to a user."""
    del admin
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
    del admin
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
        await session.refresh(row)
    return _serialize_policy(row)


@admin_router.patch("/policies/{policy_id}")
async def update_access_policy(
    policy_id: str,
    body: UpdateAccessPolicyRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Update an existing RLS or masking policy."""
    del admin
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
        await session.refresh(row)
    return _serialize_policy(row)


@admin_router.delete("/policies/{policy_id}")
async def delete_access_policy(
    policy_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete an access security policy."""
    del admin
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(KbAccessPolicyModel, policy_id)
            if row is None:
                raise HTTPException(status_code=404, detail="安全策略不存在")
            await session.delete(row)
    return {"status": "ok"}
