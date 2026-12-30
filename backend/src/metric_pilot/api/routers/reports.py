"""Saved reports CRUD, zero-LLM parallel SQL refresh, and multi-sheet XLSX export."""

import asyncio
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from metric_pilot.agents.analysis_agent import run_analysis_and_viz
from metric_pilot.agents.report_agent import _extract_kpi_items
from metric_pilot.analytics.diagnostics import (
    compute_diagnosis_diff,
    scan_deterministic_anomalies,
)
from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
)
from metric_pilot.api.routers.report_exports import (
    ReportExportRequest,
    ReportExportSection,
    _auto_fit_sheet,
    _sanitize_sheet_title,
    export_report_docx,
    export_report_pptx,
    export_report_xlsx,
    report_exports_router,
)
from metric_pilot.api.routers.sql_workbench import (
    AssistSqlRequest,
    ExplainSqlRequest,
    RunCustomSqlRequest,
    _unescape_llm_text,
    assist_custom_sql,
    explain_custom_sql,
    parse_explain_diagnostics,
    run_custom_sql,
    sql_workbench_router,
)
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    format_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ColumnMetaModel,
    KnowledgeBaseModel,
    ReportShareModel,
    SavedReportModel,
    TableMetaModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope, MetadataRepository, can_access_kb
from metric_pilot.reports.filters import (
    apply_report_filters_to_sql,
    get_kb_filter_options,
    sanitize_filter_options_for_policies,
)
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.data_policy import (
    MaskRule,
    PolicyEnforcedQueryExecutor,
    RlsRule,
    load_user_kb_policies,
)
from metric_pilot.security.sql_guard import validate_and_rewrite_sql
from metric_pilot.tools.time_tools import format_current_time_context

reports_router = APIRouter(prefix="/api/reports", tags=["reports"])
reports_router.include_router(sql_workbench_router)
reports_router.include_router(report_exports_router)

__all__ = [
    "AssistSqlRequest",
    "ExplainSqlRequest",
    "ReportExportRequest",
    "ReportExportSection",
    "RunCustomSqlRequest",
    "_auto_fit_sheet",
    "_sanitize_sheet_title",
    "_unescape_llm_text",
    "assist_custom_sql",
    "explain_custom_sql",
    "export_report_docx",
    "export_report_pptx",
    "export_report_xlsx",
    "parse_explain_diagnostics",
    "refresh_saved_report_sections",
    "reports_router",
    "run_custom_sql",
]


class PinCardRequest(BaseModel):
    """Pin a single chat result/chart card into a new or existing saved dashboard."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    saved_report_id: str | None = Field(default=None, max_length=64)
    new_report_title: str = Field(default="", max_length=256)
    card_title: str = Field(..., min_length=1, max_length=200)
    sql: str = ""
    sub_query: str = ""
    explanation: str = ""
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    chart: dict[str, Any] | None = None


class UpdateReportSectionsRequest(BaseModel):
    """Reorder, remove, or update cards inside a saved report dashboard."""

    sections: list[dict[str, Any]] = Field(..., min_length=1)
    title: str | None = Field(default=None, max_length=256)


class SaveReportRequest(BaseModel):
    """Payload to save or update a favorite executive report for zero-LLM fast refresh."""

    id: str | None = Field(default=None, max_length=64)
    report_id: str | None = Field(default=None, max_length=64)
    report_kind: str = "standard"
    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=256)
    subtitle: str = ""
    scope_note: str = ""
    kb_name: str = ""
    generated_at: str = ""
    executive_summary: str = ""
    key_findings: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    anomalies: list[str] = Field(default_factory=list)
    hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    action_items: list[dict[str, Any]] = Field(default_factory=list)
    verification_stats: dict[str, Any] | None = None
    follow_up_suggestions: list[str] = Field(default_factory=list)
    sections: list[dict[str, Any]] = Field(default_factory=list)


class SavedReportSummary(BaseModel):
    """Compact summary entry for the sidebar saved reports list."""

    id: str
    knowledge_base_id: str
    kb_name: str = ""
    report_kind: str = "standard"
    title: str
    subtitle: str = ""
    section_count: int = 0
    last_refreshed_at: str
    created_at: str
    updated_at: str


class SavedReportDetail(BaseModel):
    """Full saved report payload ready to render in ReportDashboard."""

    id: str
    knowledge_base_id: str
    report: dict[str, Any]
    last_refreshed_at: str
    refresh_elapsed_ms: int | None = None
    created_at: str
    updated_at: str


def _serialize_detail(
    row: SavedReportModel, *, refresh_elapsed_ms: int | None = None
) -> SavedReportDetail:
    rep = dict(row.report_json or {})
    rep["saved_report_id"] = row.id
    rep["knowledge_base_id"] = row.knowledge_base_id
    rep["last_refreshed_at"] = row.last_refreshed_at.isoformat()
    if refresh_elapsed_ms is not None:
        rep["refresh_elapsed_ms"] = refresh_elapsed_ms
    return SavedReportDetail(
        id=row.id,
        knowledge_base_id=row.knowledge_base_id,
        report=rep,
        last_refreshed_at=row.last_refreshed_at.isoformat(),
        refresh_elapsed_ms=refresh_elapsed_ms,
        created_at=row.created_at.isoformat(),
        updated_at=row.updated_at.isoformat(),
    )


def _cap_section_rows(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    capped: list[dict[str, Any]] = []
    for sec in sections:
        item = dict(sec)
        if isinstance(item.get("rows"), list):
            item["rows"] = item["rows"][:200]
        capped.append(item)
    return capped


async def refresh_saved_report_sections(
    db_manager: DatabaseManager,
    settings: Settings,
    scope: KnowledgeBaseScope,
    sections: list[dict[str, Any]],
    *,
    rls_rules: list[RlsRule] | None = None,
    mask_rules: list[MaskRule] | None = None,
) -> list[dict[str, Any]]:
    """Concurrently re-validate and re-execute every card's SQL with zero LLM calls."""
    dialect: str = (
        scope.dialect
        if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
        else "postgres"
    )

    async def _refresh_one(sec: dict[str, Any]) -> dict[str, Any]:
        updated = dict(sec)
        sql = str(updated.get("sql") or "").strip()
        if not sql:
            updated["status"] = "error"
            updated["error"] = updated.get("error") or "该卡片缺少可执行 SQL，无法零模型刷新"
            return updated

        try:
            validated = validate_and_rewrite_sql(
                sql,
                dialect=dialect,  # type: ignore[arg-type]
                allowed_tables=set(scope.allowed_tables),
                allowed_schema=scope.schema_name,
                max_rows=settings.sql_max_rows,
            )
            async with db_manager.session() as dw_session:
                executor: Any = resolve_query_executor(scope, dw_session, settings)
                if rls_rules or mask_rules:
                    executor = PolicyEnforcedQueryExecutor(
                        executor,
                        dialect=dialect,
                        rls_rules=rls_rules,
                        mask_rules=mask_rules,
                    )
                exec_res = await executor.execute(
                    validated.sql,
                    effective_limit=validated.effective_limit,
                    check_truncation=validated.check_truncation,
                )
        except Exception as exc:
            updated["status"] = "error"
            if isinstance(exc, ExternalDbFriendlyError):
                updated["error"] = exc.user_message
            elif is_external_db_connection_error(exc):
                updated["error"] = format_external_db_error(
                    exc, dialect=dialect, operation="刷新外部数据库卡片"
                )
            else:
                updated["error"] = str(exc)
            return updated

        cols = list(exec_res.get("columns") or [])
        rows = list(exec_res.get("rows") or [])
        updated["status"] = "done"
        updated.pop("error", None)
        updated["sql"] = validated.sql
        updated["columns"] = cols
        updated["rows"] = rows[:200]
        updated["row_count"] = int(exec_res.get("row_count", len(rows)))
        updated["truncated"] = bool(exec_res.get("truncated", False))

        if updated.get("kind") == "kpi":
            updated["kpis"] = _extract_kpi_items(cols, rows)
        elif rows:
            card_title = str(updated.get("title") or "")
            viz = run_analysis_and_viz(
                card_title,
                [{**exec_res, "sub_query": card_title}],
                stream_writer=None,
            )
            if viz.get("analytics_summary"):
                updated["analytics_summary"] = viz["analytics_summary"]
            chart_spec = viz.get("chart_spec") or {}
            if chart_spec.get("chart_type") and chart_spec.get("chart_type") != "table_only":
                updated["chart"] = {
                    "chart_type": chart_spec["chart_type"],
                    "title": card_title,
                    "option": chart_spec.get("echarts_option") or {},
                    **({"note": chart_spec["note"]} if chart_spec.get("note") else {}),
                }
            else:
                updated.pop("chart", None)
        else:
            updated.pop("chart", None)
        return updated

    return list(await asyncio.gather(*(_refresh_one(s) for s in sections)))


@reports_router.get("", response_model=list[SavedReportSummary])
async def list_saved_reports(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[SavedReportSummary]:
    """List saved favorite reports owned by the current user."""
    async with db_manager.session() as session:
        rows = (
            await session.execute(
                select(SavedReportModel)
                .where(SavedReportModel.owner_id == current_user.id)
                .order_by(desc(SavedReportModel.updated_at))
            )
        ).scalars().all()
        return [
            SavedReportSummary(
                id=row.id,
                knowledge_base_id=row.knowledge_base_id,
                kb_name=str((row.report_json or {}).get("kb_name") or ""),
                report_kind=str((row.report_json or {}).get("report_kind") or "standard"),
                title=row.title,
                subtitle=row.subtitle,
                section_count=len((row.report_json or {}).get("sections") or []),
                last_refreshed_at=row.last_refreshed_at.isoformat(),
                created_at=row.created_at.isoformat(),
                updated_at=row.updated_at.isoformat(),
            )
            for row in rows
        ]


@reports_router.post("", response_model=SavedReportDetail, status_code=201)
async def save_report(
    body: SaveReportRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> SavedReportDetail:
    """Persist a generated report into Saved Reports for instant zero-LLM refresh."""
    now = datetime.now(timezone.utc)
    report_id = (body.id or "").strip() or uuid.uuid4().hex
    clean_sections = _cap_section_rows(body.sections)

    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, body.knowledge_base_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
            if scope is not None and not can_access_kb(
                scope,
                current_user.id,
                current_user.is_admin,
                user_department_ids=current_user.department_ids,
            ):
                raise HTTPException(status_code=403, detail="无权访问该私有知识库")

            kb_name = body.kb_name or kb.name
            report_payload = {
                "report_id": body.report_id or report_id,
                "report_kind": body.report_kind or "standard",
                "saved_report_id": report_id,
                "knowledge_base_id": body.knowledge_base_id,
                "kb_name": kb_name,
                "title": body.title.strip(),
                "subtitle": body.subtitle.strip(),
                "scope_note": body.scope_note.strip(),
                "generated_at": body.generated_at or format_current_time_context(),
                "last_refreshed_at": now.isoformat(),
                "executive_summary": body.executive_summary,
                "key_findings": body.key_findings,
                "recommendations": body.recommendations,
                "anomalies": body.anomalies,
                "hypotheses": body.hypotheses,
                "action_items": body.action_items,
                "verification_stats": body.verification_stats,
                "follow_up_suggestions": body.follow_up_suggestions,
                "sections": clean_sections,
            }

            existing = await session.get(SavedReportModel, report_id)
            if existing is None:
                existing = SavedReportModel(
                    id=report_id,
                    knowledge_base_id=body.knowledge_base_id,
                    owner_id=current_user.id,
                    title=body.title.strip(),
                    subtitle=body.subtitle.strip(),
                    scope_note=body.scope_note.strip(),
                    report_json=report_payload,
                    last_refreshed_at=now,
                )
                session.add(existing)
            else:
                if existing.owner_id != current_user.id and not current_user.is_admin:
                    raise HTTPException(status_code=403, detail="无权覆盖他人的常用报表")
                if existing.owner_id is None and current_user.is_admin:
                    existing.owner_id = current_user.id
                existing.knowledge_base_id = body.knowledge_base_id
                existing.title = body.title.strip()
                existing.subtitle = body.subtitle.strip()
                existing.scope_note = body.scope_note.strip()
                existing.report_json = report_payload
                existing.last_refreshed_at = now
        await session.refresh(existing)
        return _serialize_detail(existing)


class DimensionFilterItem(BaseModel):
    """Single global dimension equality filter applied across report cards."""

    column: str = Field(..., min_length=1, max_length=128)
    value: str = Field(..., min_length=1, max_length=256)


class ReportFilterRequest(BaseModel):
    """Zero-LLM global date/dimension filter execution request for a report."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sections: list[dict[str, Any]] = Field(default_factory=list)
    date_start: str | None = Field(default=None, max_length=32)
    date_end: str | None = Field(default=None, max_length=32)
    date_column: str | None = Field(default=None, max_length=128)
    dimension_filters: list[DimensionFilterItem] = Field(default_factory=list)


class CreateReportShareRequest(BaseModel):
    """Create an expiring read-only snapshot share link for a saved report."""

    expires_in_days: int = Field(default=7, ge=0, le=365)
    hide_sql: bool = True


def _serialize_share(row: ReportShareModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "token": row.token,
        "saved_report_id": row.saved_report_id,
        "title": row.title,
        "share_path": f"/?share={row.token}",
        "hide_sql": bool(row.hide_sql),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "is_revoked": bool(row.is_revoked),
        "view_count": int(row.view_count or 0),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


@reports_router.get("/filter-options/{kb_id}")
async def get_report_filter_options(
    kb_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return selectable date columns and low-cardinality dimensions for report filtering."""
    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(kb_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            kb_id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )
        opts = await get_kb_filter_options(session, kb_id)
        return sanitize_filter_options_for_policies(
            opts, rls_rules=rls_rules, mask_rules=mask_rules
        )


@reports_router.post("/filter")
async def apply_global_report_filters(
    body: ReportFilterRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Apply global date/dimension filters via sqlglot AST and re-run report cards with 0 LLM."""
    started = time.perf_counter()
    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            scope.id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )
        tables = (
            await session.execute(
                select(TableMetaModel).where(TableMetaModel.knowledge_base_id == scope.id)
            )
        ).scalars().all()
        cols = (
            await session.execute(
                select(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == scope.id)
            )
        ).scalars().all()
        opts = await get_kb_filter_options(session, scope.id)

    tmap = {t.id: t.name.lower() for t in tables}
    table_columns: dict[str, set[str]] = {}
    for c in cols:
        tname = tmap.get(c.table_id)
        if tname:
            table_columns.setdefault(tname, set()).add(c.name.lower())

    candidate_dates = [d["column"] for d in opts.get("date_columns") or [] if d.get("column")]
    dialect = (
        scope.dialect
        if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
        else "postgres"
    )
    dim_payload = [{"column": d.column, "value": d.value} for d in body.dimension_filters]

    rewritten_sections: list[dict[str, Any]] = []
    applied_count = 0
    for sec in body.sections:
        item = dict(sec)
        base_sql = str(item.get("base_sql") or item.get("sql") or "").strip()
        item["base_sql"] = base_sql
        if base_sql:
            try:
                new_sql, did_apply = apply_report_filters_to_sql(
                    base_sql,
                    dialect=dialect,
                    table_columns=table_columns,
                    date_start=body.date_start,
                    date_end=body.date_end,
                    date_column=body.date_column,
                    dimension_filters=dim_payload,
                    candidate_date_columns=candidate_dates,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            item["sql"] = new_sql
            if did_apply:
                applied_count += 1
        rewritten_sections.append(item)

    refreshed = await refresh_saved_report_sections(
        db_manager,
        settings,
        scope,
        rewritten_sections,
        rls_rules=rls_rules,
        mask_rules=mask_rules,
    )
    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    parts: list[str] = []
    if body.date_start or body.date_end:
        parts.append(f"日期 {body.date_start or '不限'} ~ {body.date_end or '不限'}")
    for d in body.dimension_filters:
        parts.append(f"{d.column}={d.value}")
    return {
        "sections": refreshed,
        "applied_count": applied_count,
        "elapsed_ms": elapsed_ms,
        "filter_summary": " · ".join(parts) if parts else "未应用筛选（已还原原始口径）",
    }


@reports_router.get("/shared/{token}")
async def get_public_shared_report(
    token: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Public read-only endpoint returning an unexpired, unrevoked report snapshot."""
    now = datetime.now(timezone.utc)
    async with db_manager.session() as session:
        async with session.begin():
            row = (
                await session.execute(
                    select(ReportShareModel).where(ReportShareModel.token == token.strip())
                )
            ).scalar_one_or_none()
            if row is None:
                raise HTTPException(status_code=404, detail="分享链接不存在")
            if row.is_revoked:
                raise HTTPException(status_code=410, detail="该分享链接已被撤销")
            if row.expires_at is not None:
                exp_at = row.expires_at
                if exp_at.tzinfo is None:
                    exp_at = exp_at.replace(tzinfo=timezone.utc)
                if exp_at <= now:
                    raise HTTPException(status_code=410, detail="该分享链接已过期")
            row.view_count = int(row.view_count or 0) + 1
            payload = {
                "id": row.id,
                "title": row.title,
                "hide_sql": bool(row.hide_sql),
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                "view_count": int(row.view_count),
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "report": dict(row.snapshot_json or {}),
            }
    return payload


@reports_router.delete("/shares/{share_id}")
async def revoke_report_share(
    share_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Revoke an existing report share link."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(ReportShareModel, share_id)
            if row is None:
                raise HTTPException(status_code=404, detail="分享记录不存在")
            if row.owner_id != current_user.id and not current_user.is_admin:
                raise HTTPException(status_code=403, detail="无权撤销他人的分享链接")
            row.is_revoked = True
            await record_admin_audit(
                session,
                actor=current_user,
                action="report_share.revoke",
                target_type="report_share",
                target_id=share_id,
                detail={"saved_report_id": row.saved_report_id},
            )
    return {"status": "ok"}


@reports_router.post("/{report_id}/share", status_code=201)
async def create_report_share(
    report_id: str,
    body: CreateReportShareRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Generate a read-only expiring snapshot share link for a saved report."""
    now = datetime.now(timezone.utc)
    expires_at = (
        now + timedelta(days=int(body.expires_in_days)) if body.expires_in_days > 0 else None
    )
    async with db_manager.session() as session:
        async with session.begin():
            report_row = await session.get(SavedReportModel, report_id)
            if report_row is None:
                raise HTTPException(status_code=404, detail="常用报表不存在")
            if report_row.owner_id != current_user.id and not current_user.is_admin:
                raise HTTPException(status_code=403, detail="无权分享他人的常用报表")
            snapshot = dict(report_row.report_json or {})
            snapshot.pop("saved_report_id", None)
            if body.hide_sql:
                clean_secs: list[dict[str, Any]] = []
                for sec in snapshot.get("sections") or []:
                    s_copy = dict(sec)
                    s_copy.pop("sql", None)
                    s_copy.pop("base_sql", None)
                    clean_secs.append(s_copy)
                snapshot["sections"] = clean_secs
            share = ReportShareModel(
                id=f"shr_{uuid.uuid4().hex[:12]}",
                token=secrets.token_urlsafe(24),
                saved_report_id=report_row.id,
                owner_id=current_user.id,
                title=report_row.title,
                hide_sql=bool(body.hide_sql),
                snapshot_json=snapshot,
                expires_at=expires_at,
                is_revoked=False,
                view_count=0,
            )
            session.add(share)
            await record_admin_audit(
                session,
                actor=current_user,
                action="report_share.create",
                target_type="report_share",
                target_id=share.id,
                detail={
                    "saved_report_id": report_row.id,
                    "hide_sql": bool(body.hide_sql),
                    "expires_in_days": body.expires_in_days,
                },
            )
        await session.refresh(share)
    return _serialize_share(share)


@reports_router.get("/{report_id}/shares")
async def list_report_shares(
    report_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List share links created for a saved report."""
    async with db_manager.session() as session:
        report_row = await session.get(SavedReportModel, report_id)
        if report_row is None:
            raise HTTPException(status_code=404, detail="常用报表不存在")
        if report_row.owner_id != current_user.id and not current_user.is_admin:
            raise HTTPException(status_code=403, detail="无权查看他人的分享记录")
        rows = (
            await session.execute(
                select(ReportShareModel)
                .where(ReportShareModel.saved_report_id == report_id)
                .order_by(desc(ReportShareModel.created_at))
            )
        ).scalars().all()
    return [_serialize_share(r) for r in rows]


@reports_router.post("/pin-card", response_model=SavedReportDetail, status_code=201)
async def pin_card_to_report(
    body: PinCardRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> SavedReportDetail:
    """Pin a chat chart/table card into an existing or brand-new custom dashboard."""
    now = datetime.now(timezone.utc)
    card_title = body.card_title.strip() or "固定分析卡片"
    new_section: dict[str, Any] = {
        "id": f"pin_{uuid.uuid4().hex[:8]}",
        "kind": "chart" if body.chart else "table",
        "title": card_title,
        "sub_query": (body.sub_query or card_title).strip(),
        "explanation": body.explanation.strip(),
        "status": "done",
        "sql": body.sql.strip(),
        "base_sql": body.sql.strip(),
        "columns": list(body.columns),
        "rows": list(body.rows[:200]),
        "row_count": len(body.rows),
        "truncated": len(body.rows) > 200,
    }
    if body.chart:
        new_section["chart"] = dict(body.chart)

    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, body.knowledge_base_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
            if scope is not None and not can_access_kb(
                scope,
                current_user.id,
                current_user.is_admin,
                user_department_ids=current_user.department_ids,
            ):
                raise HTTPException(status_code=403, detail="无权访问该私有知识库")

            if body.saved_report_id:
                report_row = await session.get(SavedReportModel, body.saved_report_id)
                if report_row is None or (
                    report_row.owner_id != current_user.id and not current_user.is_admin
                ):
                    raise HTTPException(status_code=404, detail="目标常用报表不存在")
                if report_row.knowledge_base_id != body.knowledge_base_id:
                    raise HTTPException(status_code=400, detail="卡片与目标看板所属知识库不一致")
                payload = dict(report_row.report_json or {})
                sections = list(payload.get("sections") or [])
                sections.append(new_section)
                payload["sections"] = _cap_section_rows(sections)
                payload["last_refreshed_at"] = now.isoformat()
                report_row.report_json = payload
                report_row.last_refreshed_at = now
                target_row = report_row
            else:
                report_id = uuid.uuid4().hex
                dashboard_title = (
                    body.new_report_title.strip() or f"{card_title[:32]} · 自定义看板"
                )
                payload = {
                    "report_id": report_id,
                    "report_kind": "custom",
                    "saved_report_id": report_id,
                    "knowledge_base_id": body.knowledge_base_id,
                    "kb_name": kb.name,
                    "title": dashboard_title,
                    "subtitle": "由对话分析卡片固定组装，支持零模型刷新与分享推送",
                    "scope_note": "",
                    "generated_at": format_current_time_context(),
                    "last_refreshed_at": now.isoformat(),
                    "executive_summary": "",
                    "key_findings": [],
                    "recommendations": [],
                    "sections": [new_section],
                }
                target_row = SavedReportModel(
                    id=report_id,
                    knowledge_base_id=body.knowledge_base_id,
                    owner_id=current_user.id,
                    title=dashboard_title,
                    subtitle=payload["subtitle"],
                    scope_note="",
                    report_json=payload,
                    last_refreshed_at=now,
                )
                session.add(target_row)
        await session.refresh(target_row)
        return _serialize_detail(target_row)


@reports_router.patch("/{report_id}/sections", response_model=SavedReportDetail)
async def update_report_sections(
    report_id: str,
    body: UpdateReportSectionsRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> SavedReportDetail:
    """Persist reordered, removed, or renamed cards inside a saved report dashboard."""
    if not body.sections:
        raise HTTPException(status_code=400, detail="看板至少需要保留一张卡片")
    now = datetime.now(timezone.utc)
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(SavedReportModel, report_id)
            if row is None or (
                row.owner_id != current_user.id and not current_user.is_admin
            ):
                raise HTTPException(status_code=404, detail="常用报表不存在")
            payload = dict(row.report_json or {})
            payload["sections"] = _cap_section_rows(body.sections)
            if body.title is not None and body.title.strip():
                clean_title = body.title.strip()
                row.title = clean_title
                payload["title"] = clean_title
            row.report_json = payload
            row.updated_at = now
        await session.refresh(row)
        return _serialize_detail(row)


@reports_router.get("/{report_id}", response_model=SavedReportDetail)
async def get_saved_report(
    report_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> SavedReportDetail:
    """Return a single saved report payload owned by the current user."""
    async with db_manager.session() as session:
        row = await session.get(SavedReportModel, report_id)
        if row is None or row.owner_id != current_user.id:
            raise HTTPException(status_code=404, detail="常用报表不存在")
        return _serialize_detail(row)


@reports_router.delete("/{report_id}")
async def delete_saved_report(
    report_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a saved report owned by the current user."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(SavedReportModel, report_id)
            if row is None or row.owner_id != current_user.id:
                raise HTTPException(status_code=404, detail="常用报表不存在")
            await session.delete(row)
        return {"status": "ok"}


@reports_router.post("/{report_id}/refresh", response_model=SavedReportDetail)
async def refresh_saved_report(
    report_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> SavedReportDetail:
    """Re-execute saved SQL cards concurrently with zero LLM calls and return updated data."""
    started = time.perf_counter()

    async with db_manager.session() as session:
        row = await session.get(SavedReportModel, report_id)
        if row is None or row.owner_id != current_user.id:
            raise HTTPException(status_code=404, detail="常用报表不存在")
        kb_id = row.knowledge_base_id
        current_report = dict(row.report_json or {})
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(kb_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权刷新该私有知识库报表")
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            kb_id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )

    prev_report = dict(current_report)
    sections = list(current_report.get("sections") or [])
    refreshed_sections = await refresh_saved_report_sections(
        db_manager,
        settings,
        scope,
        sections,
        rls_rules=rls_rules,
        mask_rules=mask_rules,
    )
    refreshed_anomalies = scan_deterministic_anomalies(refreshed_sections)
    refresh_diff = compute_diagnosis_diff(prev_report, refreshed_sections, refreshed_anomalies)

    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    now = datetime.now(timezone.utc)
    now_display = format_current_time_context()

    current_report["sections"] = refreshed_sections
    current_report["generated_at"] = now_display
    current_report["last_refreshed_at"] = now.isoformat()
    current_report["refresh_elapsed_ms"] = elapsed_ms
    current_report["refresh_diff"] = refresh_diff
    if current_report.get("report_kind") == "autonomous_diagnosis" and refreshed_anomalies:
        current_report["anomalies"] = refreshed_anomalies

    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(SavedReportModel, report_id)
            if row is None:
                raise HTTPException(status_code=404, detail="常用报表不存在")
            row.report_json = current_report
            row.last_refreshed_at = now
        await session.refresh(row)
        return _serialize_detail(row, refresh_elapsed_ms=elapsed_ms)
