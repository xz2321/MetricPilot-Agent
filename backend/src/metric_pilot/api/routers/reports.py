"""Saved reports CRUD, zero-LLM parallel SQL refresh, and multi-sheet XLSX export."""

import asyncio
import io
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from metric_pilot.agents.analysis_agent import run_analysis_and_viz
from metric_pilot.agents.report_agent import _extract_kpi_items
from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object
from metric_pilot.analytics.diagnostics import (
    compute_diagnosis_diff,
    scan_deterministic_anomalies,
)
from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_fast_llm,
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
from metric_pilot.reports.exporters import build_report_docx, build_report_pptx
from metric_pilot.reports.filters import apply_report_filters_to_sql, get_kb_filter_options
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

_INVALID_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")


class ReportExportSection(BaseModel):
    """Single card data payload included in an exported Excel workbook."""

    id: str = ""
    title: str
    kind: str = "chart"
    sql: str = ""
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    kpis: list[dict[str, Any]] = Field(default_factory=list)


class ReportExportRequest(BaseModel):
    """Report payload sent by the frontend for multi-sheet XLSX export."""

    title: str = "MetricPilot 分析报表"
    subtitle: str = ""
    scope_note: str = ""
    kb_name: str = ""
    generated_at: str = ""
    executive_summary: str = ""
    key_findings: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    action_items: list[dict[str, Any]] = Field(default_factory=list)
    sections: list[ReportExportSection] = Field(default_factory=list)
    chart_images: dict[str, str] = Field(default_factory=dict)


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


class RunCustomSqlRequest(BaseModel):
    """Inline analyst SQL tweak request with mandatory read-only guardrails & RLS."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=20000)
    title: str = Field(default="自定义 SQL 查询", max_length=200)
    kind: str = Field(default="chart", max_length=32)
    saved_report_id: str | None = Field(default=None, max_length=64)
    section_id: str | None = Field(default=None, max_length=64)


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
                if existing.owner_id not in (None, current_user.id):
                    raise HTTPException(status_code=403, detail="无权覆盖他人的常用报表")
                existing.owner_id = existing.owner_id or current_user.id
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
        return await get_kb_filter_options(session, kb_id)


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
                    report_row.owner_id not in (None, current_user.id)
                    and not current_user.is_admin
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


class ExplainSqlRequest(BaseModel):
    """Request payload for read-only SQL EXPLAIN plan inspection."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=20000)


class AssistSqlRequest(BaseModel):
    """Request payload for AI SQL explanation or optimization."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=20000)
    action: Literal["explain", "optimize"] = "explain"


def parse_explain_diagnostics(dialect: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract seq-scan warnings, estimated rows/cost, and readable plan lines from EXPLAIN."""
    plan_lines: list[str] = []
    has_seq_scan = False
    estimated_rows: int | None = None
    estimated_cost: float | None = None
    warnings: list[str] = []

    if dialect == "postgres" and rows:
        first_val = next(iter(rows[0].values()), None)
        parsed_json: Any = None
        if isinstance(first_val, (list, dict)):
            parsed_json = first_val
        elif isinstance(first_val, str) and first_val.strip().startswith(("[", "{")):
            try:
                parsed_json = json.loads(first_val)
            except Exception:
                parsed_json = None

        if isinstance(parsed_json, list) and parsed_json and isinstance(parsed_json[0], dict):
            root_plan = parsed_json[0].get("Plan")
            if isinstance(root_plan, dict):
                estimated_rows = int(root_plan.get("Plan Rows") or 0)
                estimated_cost = round(float(root_plan.get("Total Cost") or 0.0), 2)

                def _walk(node: dict[str, Any], depth: int = 0) -> None:
                    nonlocal has_seq_scan
                    ntype = str(node.get("Node Type") or "")
                    rel = str(node.get("Relation Name") or "")
                    rows_est = node.get("Plan Rows")
                    cost_est = node.get("Total Cost")
                    indent = "  " * depth
                    label = f"{indent}{ntype}"
                    if rel:
                        label += f" on {rel}"
                    if rows_est is not None or cost_est is not None:
                        label += f" (rows={rows_est}, cost={cost_est})"
                    plan_lines.append(label)
                    if "Seq Scan" in ntype:
                        has_seq_scan = True
                        if rel and int(rows_est or 0) >= 1000:
                            warnings.append(
                                f"表 {rel} 触发全表扫描（Seq Scan，预估 {rows_est} 行），建议添加时间或索引列过滤条件。"
                            )
                    for child in node.get("Plans") or []:
                        if isinstance(child, dict):
                            _walk(child, depth + 1)

                _walk(root_plan)
        else:
            for r in rows:
                line = " | ".join(str(v) for v in r.values() if v is not None)
                plan_lines.append(line)
                if "Seq Scan" in line:
                    has_seq_scan = True
    else:
        for r in rows:
            line = " | ".join(f"{k}: {v}" for k, v in r.items() if v is not None)
            plan_lines.append(line)
            if str(r.get("type") or "").upper() == "ALL" or "FULL" in line.upper():
                has_seq_scan = True
            if estimated_rows is None and isinstance(r.get("rows"), (int, float)):
                estimated_rows = int(r["rows"])

    if has_seq_scan and not warnings:
        warnings.append("检测到全表扫描（Seq Scan / ALL），大表查询建议补充索引过滤或聚合条件。")
    if estimated_rows is not None and estimated_rows >= 50000:
        warnings.append(f"预估扫描/输出行数较高（约 {estimated_rows:,} 行），建议增加 LIMIT 或时间窗口。")
    if not warnings:
        warnings.append("执行计划健康，未发现明显性能风险。")

    return {
        "has_seq_scan": has_seq_scan,
        "estimated_rows": estimated_rows,
        "estimated_cost": estimated_cost,
        "warnings": warnings,
        "plan_lines": plan_lines[:60],
    }


@reports_router.post("/explain-sql")
async def explain_custom_sql(
    body: ExplainSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Run read-only EXPLAIN diagnostics for a validated SQL query in SQL Workbench."""
    started = time.perf_counter()
    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            body.knowledge_base_id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )

    dialect: str = (
        scope.dialect
        if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
        else "postgres"
    )
    if dialect == "mssql":
        raise HTTPException(status_code=400, detail="当前 SQL Server 连接器暂不支持 EXPLAIN 体检")

    try:
        validated = validate_and_rewrite_sql(
            body.sql,
            dialect=dialect,  # type: ignore[arg-type]
            allowed_tables=set(scope.allowed_tables),
            allowed_schema=scope.schema_name,
            max_rows=settings.sql_max_rows,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SQL 安全校验未通过：{exc}") from exc

    sql_to_explain = validated.sql
    if rls_rules:
        policy_exec = PolicyEnforcedQueryExecutor(
            None,  # type: ignore[arg-type]
            dialect=dialect,
            rls_rules=rls_rules,
            mask_rules=mask_rules,
        )
        try:
            sql_to_explain = policy_exec.rewrite_sql(sql_to_explain)
        except Exception:
            pass

    explain_sql = (
        f"EXPLAIN (FORMAT JSON) {sql_to_explain}"
        if dialect == "postgres"
        else f"EXPLAIN {sql_to_explain}"
    )

    try:
        async with db_manager.session() as dw_session:
            executor: Any = resolve_query_executor(scope, dw_session, settings)
            exec_res = await executor.execute(explain_sql, effective_limit=100, check_truncation=False)
    except ExternalDbFriendlyError as exc:
        raise HTTPException(status_code=400, detail=exc.user_message) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"EXPLAIN 执行失败：{exc}") from exc

    diag = parse_explain_diagnostics(dialect, list(exec_res.get("rows") or []))
    return {
        "sql": validated.sql,
        "dialect": dialect,
        "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
        **diag,
    }


def _unescape_llm_text(text: str) -> str:
    """Convert double-escaped literal newlines/tabs from LLM JSON strings into real whitespace."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n")
    cleaned = cleaned.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "  ")
    return cleaned.strip()


@reports_router.post("/assist-sql")
async def assist_custom_sql(
    body: AssistSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    fast_llm: Annotated[BaseChatModel, Depends(get_fast_llm)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Use fast LLM to explain or optimize a read-only SQL query inside SQL Workbench."""
    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        catalog = await repo.get_knowledge_base_catalog(body.knowledge_base_id)

    tables_brief = [
        f"{t['name']}({', '.join(c['name'] for c in (t.get('columns') or [])[:12])})"
        for t in (catalog or {}).get("tables", [])[:10]
    ]
    action_label = "逐段用通俗中文解释查询逻辑与指标口径" if body.action == "explain" else "检查性能隐患、边界风险（如除零、NULL、笛卡尔积、缺 LIMIT）并给出优化后 SQL"
    sys_prompt = (
        "你是 MetricPilot 的资深 SQL 分析师副驾驶。"
        "请严格输出 JSON 对象："
        '{"explanation": "中文解释", "tips": ["建议1", "建议2"], "suggested_sql": "仅优化模式给出只读 SELECT/WITH SQL，否则为空字符串"}。'
    )
    user_prompt = (
        f"任务：{action_label}\n"
        f"方言：{scope.dialect}\n"
        f"相关表结构：{'; '.join(tables_brief)}\n"
        f"待处理 SQL：\n{body.sql.strip()}"
    )
    try:
        resp = await fast_llm.ainvoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=user_prompt)]
        )
        raw_text = _extract_text(resp)
        try:
            parsed = _parse_json_object(raw_text) or {}
        except Exception:
            parsed = {}
        tips = parsed.get("tips") if isinstance(parsed.get("tips"), list) else []
        suggested = _unescape_llm_text(str(parsed.get("suggested_sql") or ""))
        explanation = _unescape_llm_text(str(parsed.get("explanation") or raw_text))
        return {
            "action": body.action,
            "explanation": explanation or "已完成 SQL 分析。",
            "tips": [_unescape_llm_text(str(t)) for t in tips if str(t).strip()][:6],
            "suggested_sql": suggested if body.action == "optimize" else "",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI SQL 副驾驶调用失败：{exc}") from exc


@reports_router.post("/run-sql")
async def run_custom_sql(
    body: RunCustomSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Execute an analyst-tweaked read-only SQL query with AST guardrails, RLS, and masking."""
    started = time.perf_counter()
    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            body.knowledge_base_id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )

    dialect: str = (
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
            max_rows=settings.sql_max_rows,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SQL 安全校验未通过：{exc}") from exc

    try:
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
    except ExternalDbFriendlyError as exc:
        raise HTTPException(status_code=400, detail=exc.user_message) from exc
    except Exception as exc:
        if is_external_db_connection_error(exc):
            raise HTTPException(
                status_code=400,
                detail=format_external_db_error(exc, dialect=dialect, operation="执行自定义 SQL"),
            ) from exc
        raise HTTPException(status_code=400, detail=f"SQL 执行失败：{exc}") from exc

    cols = list(exec_res.get("columns") or [])
    rows = list(exec_res.get("rows") or [])
    row_count = int(exec_res.get("row_count", len(rows)))
    truncated = bool(exec_res.get("truncated", False))
    kpis: list[dict[str, Any]] = []
    chart_payload: dict[str, Any] | None = None
    card_title = body.title.strip() or "自定义 SQL 查询"

    if body.kind == "kpi":
        kpis = _extract_kpi_items(cols, rows)
    elif rows:
        viz = run_analysis_and_viz(
            card_title,
            [{**exec_res, "sub_query": card_title}],
            stream_writer=None,
        )
        chart_spec = viz.get("chart_spec") or {}
        if chart_spec.get("chart_type") and chart_spec.get("chart_type") != "table_only":
            chart_payload = {
                "chart_type": chart_spec["chart_type"],
                "title": card_title,
                "option": chart_spec.get("echarts_option") or {},
            }

    persisted = False
    if body.saved_report_id and body.section_id:
        async with db_manager.session() as session:
            async with session.begin():
                report_row = await session.get(SavedReportModel, body.saved_report_id)
                if report_row is not None and (
                    report_row.owner_id in (None, current_user.id) or current_user.is_admin
                ):
                    payload = dict(report_row.report_json or {})
                    new_secs: list[dict[str, Any]] = []
                    updated_flag = False
                    for sec in payload.get("sections") or []:
                        s_copy = dict(sec)
                        if s_copy.get("id") == body.section_id:
                            s_copy["status"] = "done"
                            s_copy.pop("error", None)
                            s_copy["sql"] = validated.sql
                            s_copy["base_sql"] = validated.sql
                            s_copy["columns"] = cols
                            s_copy["rows"] = rows[:200]
                            s_copy["row_count"] = row_count
                            s_copy["truncated"] = truncated
                            if kpis:
                                s_copy["kpis"] = kpis
                            if chart_payload:
                                s_copy["chart"] = chart_payload
                            else:
                                s_copy.pop("chart", None)
                            updated_flag = True
                        new_secs.append(s_copy)
                    if updated_flag:
                        payload["sections"] = new_secs
                        now = datetime.now(timezone.utc)
                        payload["last_refreshed_at"] = now.isoformat()
                        report_row.report_json = payload
                        report_row.last_refreshed_at = now
                        persisted = True

    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    return {
        "sql": validated.sql,
        "columns": cols,
        "rows": rows[:200],
        "row_count": row_count,
        "truncated": truncated,
        "chart": chart_payload,
        "kpis": kpis,
        "elapsed_ms": elapsed_ms,
        "persisted": persisted,
    }


@reports_router.post("/export-docx")
async def export_report_docx(
    body: ReportExportRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> Response:
    """Export a report with embedded chart PNG snapshots into a Word (.docx) briefing."""
    del current_user
    content = build_report_docx(body)
    safe_name = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", body.title).strip("_") or "metricpilot-report"
    encoded_name = quote(f"{safe_name}.docx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": (
                f'attachment; filename="metricpilot-report.docx"; filename*=UTF-8\'\'{encoded_name}'
            )
        },
    )


@reports_router.post("/export-pptx")
async def export_report_pptx(
    body: ReportExportRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> Response:
    """Export a report with embedded chart PNG snapshots into a 16:9 PowerPoint (.pptx) deck."""
    del current_user
    content = build_report_pptx(body)
    safe_name = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", body.title).strip("_") or "metricpilot-report"
    encoded_name = quote(f"{safe_name}.pptx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={
            "Content-Disposition": (
                f'attachment; filename="metricpilot-report.pptx"; filename*=UTF-8\'\'{encoded_name}'
            )
        },
    )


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
                row.owner_id not in (None, current_user.id) and not current_user.is_admin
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


def _sanitize_sheet_title(raw: str, used: set[str]) -> str:
    clean = _INVALID_SHEET_CHARS.sub("_", (raw or "").strip()) or "Sheet"
    base = clean[:27]
    candidate = clean[:31]
    counter = 2
    while candidate in used:
        suffix = f"_{counter}"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        counter += 1
    used.add(candidate)
    return candidate


def _auto_fit_sheet(ws: Any, max_col: int) -> None:
    for col_idx in range(1, max_col + 1):
        max_len = 10
        for row in ws.iter_rows(min_col=col_idx, max_col=col_idx):
            cell_val = str(row[0].value or "")
            # Count CJK characters as wider glyphs for readable column width
            weighted = sum(2 if ord(ch) > 127 else 1 for ch in cell_val)
            if weighted > max_len:
                max_len = weighted
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 48)


@reports_router.post("/export-xlsx")
async def export_report_xlsx(
    body: ReportExportRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> Response:
    """Export a generated multi-card report into a styled multi-sheet Excel workbook."""
    del current_user
    wb = Workbook()
    used_titles: set[str] = set()

    header_font = Font(bold=True, color="1E1B4B")
    header_fill = PatternFill(start_color="E0E7FF", end_color="E0E7FF", fill_type="solid")
    title_font = Font(bold=True, size=14, color="0F172A")
    label_font = Font(bold=True, color="334155")

    summary_ws = wb.active
    assert summary_ws is not None
    summary_ws.title = _sanitize_sheet_title("报表摘要", used_titles)
    summary_ws.append([body.title])
    summary_ws["A1"].font = title_font

    meta_rows = [
        ("副标题", body.subtitle),
        ("知识库", body.kb_name),
        ("统计口径", body.scope_note),
        ("生成时间", body.generated_at),
        ("管理层综述", body.executive_summary),
    ]
    for label, val in meta_rows:
        if val:
            r_idx = summary_ws.max_row + 1
            summary_ws.cell(row=r_idx, column=1, value=label).font = label_font
            cell = summary_ws.cell(row=r_idx, column=2, value=val)
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    if body.key_findings:
        summary_ws.append([])
        r_idx = summary_ws.max_row + 1
        summary_ws.cell(row=r_idx, column=1, value="关键发现").font = header_font
        summary_ws.cell(row=r_idx, column=1).fill = header_fill
        summary_ws.cell(row=r_idx, column=2, value="详情").font = header_font
        summary_ws.cell(row=r_idx, column=2).fill = header_fill
        for idx, finding in enumerate(body.key_findings, start=1):
            summary_ws.append([f"{idx}", finding])

    if body.hypotheses:
        summary_ws.append([])
        r_idx = summary_ws.max_row + 1
        summary_ws.cell(row=r_idx, column=1, value="自主假设验证").font = header_font
        summary_ws.cell(row=r_idx, column=1).fill = header_fill
        summary_ws.cell(row=r_idx, column=2, value="裁定与证据").font = header_font
        summary_ws.cell(row=r_idx, column=2).fill = header_fill
        for h in body.hypotheses:
            verdict = str(h.get("verdict") or "")
            summary_ws.append(
                [
                    f"[{verdict}] {h.get('hypothesis', '')}",
                    str(h.get("evidence_summary") or ""),
                ]
            )

    if body.recommendations:
        summary_ws.append([])
        r_idx = summary_ws.max_row + 1
        summary_ws.cell(row=r_idx, column=1, value="行动建议").font = header_font
        summary_ws.cell(row=r_idx, column=1).fill = header_fill
        summary_ws.cell(row=r_idx, column=2, value="内容").font = header_font
        summary_ws.cell(row=r_idx, column=2).fill = header_fill
        for idx, rec in enumerate(body.recommendations, start=1):
            summary_ws.append([f"{idx}", rec])

    _auto_fit_sheet(summary_ws, 2)

    for sec in body.sections:
        if not sec.rows and not sec.kpis:
            continue
        ws = wb.create_sheet(title=_sanitize_sheet_title(sec.title, used_titles))
        cols = list(sec.columns) or (list(sec.rows[0].keys()) if sec.rows else [])
        if cols:
            ws.append(cols)
            for c_idx in range(1, len(cols) + 1):
                cell = ws.cell(row=1, column=c_idx)
                cell.font = header_font
                cell.fill = header_fill
            for row in sec.rows[:5000]:
                ws.append([row.get(col) for col in cols])
            if sec.sql:
                ws.append([])
                ws.append(["SQL 口径", sec.sql])
            _auto_fit_sheet(ws, len(cols))

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    safe_name = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", body.title).strip("_") or "metricpilot-report"
    encoded_name = quote(f"{safe_name}.xlsx")
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="metricpilot-report.xlsx"; filename*=UTF-8\'\'{encoded_name}'
            )
        },
    )
