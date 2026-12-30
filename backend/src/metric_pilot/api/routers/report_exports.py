"""Report export endpoints: styled multi-sheet XLSX, Word (.docx), and PowerPoint (.pptx)."""

import io
import re
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from metric_pilot.api.dependencies import get_current_user
from metric_pilot.reports.exporters import build_report_docx, build_report_pptx
from metric_pilot.security.auth import CurrentUser

report_exports_router = APIRouter()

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


@report_exports_router.post("/export-docx")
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


@report_exports_router.post("/export-pptx")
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


@report_exports_router.post("/export-xlsx")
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
