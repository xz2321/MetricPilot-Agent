"""Saved reports CRUD, zero-LLM parallel SQL refresh, and multi-sheet XLSX export."""

import asyncio
import io
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from metric_pilot.agents.analysis_agent import run_analysis_and_viz
from metric_pilot.agents.report_agent import _extract_kpi_items
from metric_pilot.analytics.diagnostics import (
    compute_diagnosis_diff,
    scan_deterministic_anomalies,
)
from metric_pilot.api.dependencies import get_app_settings, get_current_user, get_db_manager
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    format_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import KnowledgeBaseModel, SavedReportModel
from metric_pilot.db.repositories import KnowledgeBaseScope, MetadataRepository, can_access_kb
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
    dialect: str = scope.dialect if scope.dialect in {"mysql", "starrocks", "doris"} else "postgres"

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
