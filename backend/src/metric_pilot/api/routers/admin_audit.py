"""Administrator endpoints for SQL query audit logs and admin action audit logs."""

from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, or_, select

from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    AdminAuditLogModel,
    MessageModel,
    QueryAuditLogModel,
)
from metric_pilot.observability.tracing import trace_ring_store
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser

admin_audit_router = APIRouter()

@admin_audit_router.get("/audit-logs")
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


@admin_audit_router.post("/audit-logs/batch-delete")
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



@admin_audit_router.delete("/audit-logs")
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



@admin_audit_router.get("/audit-logs/{log_id}")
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



@admin_audit_router.get("/admin-audit-logs")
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


@admin_audit_router.post("/admin-audit-logs/batch-delete")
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



@admin_audit_router.delete("/admin-audit-logs")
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

@admin_audit_router.get("/traces")
async def list_admin_traces(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    """List recent OpenTelemetry multi-agent request traces from the ring buffer."""
    del admin
    return {
        "otel_enabled": bool(getattr(settings, "otel_enabled", True)),
        "otlp_configured": bool((getattr(settings, "otel_exporter_otlp_endpoint", "") or "").strip()),
        "service_name": str(getattr(settings, "otel_service_name", "metric-pilot") or "metric-pilot"),
        "traces": trace_ring_store.list_traces(limit=limit),
    }


@admin_audit_router.get("/traces/{trace_id}")
async def get_admin_trace_detail(
    trace_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
) -> dict[str, Any]:
    """Return a single OpenTelemetry trace with full span waterfall."""
    del admin
    trace_obj = trace_ring_store.get_trace(trace_id)
    if trace_obj is None:
        raise HTTPException(status_code=404, detail="未找到对应链路记录（可能已被环形缓冲淘汰）")
    return trace_obj
