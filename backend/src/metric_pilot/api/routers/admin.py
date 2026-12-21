"""Administrator endpoints for user lifecycle, RBAC roles, and platform overview."""

import re
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select

from metric_pilot.api.dependencies import get_db_manager, require_admin
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    KnowledgeBaseModel,
    McpServerModel,
    QueryAuditLogModel,
    SavedReportModel,
    SessionModel,
    UserModel,
)
from metric_pilot.security.auth import CurrentUser, hash_password

admin_router = APIRouter(prefix="/api/admin", tags=["admin"])

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


class AdminCreateUserRequest(BaseModel):
    """Admin-initiated user creation payload."""

    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=64)
    role: Literal["admin", "user"] = "user"


class AdminUpdateUserRequest(BaseModel):
    """Admin update for display name, role, or active status."""

    display_name: str | None = Field(default=None, max_length=64)
    role: Literal["admin", "user"] | None = None
    is_active: bool | None = None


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

    return [
        {
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name or u.username,
            "role": "admin" if u.role == "admin" else "user",
            "is_active": bool(u.is_active),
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

        await session.refresh(user)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": "admin" if user.role == "admin" else "user",
        "is_active": bool(user.is_active),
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
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ],
    }
