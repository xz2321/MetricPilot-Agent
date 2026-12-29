"""Word (.docx) and PowerPoint (.pptx) report exporters with embedded chart snapshots."""

import base64
import io
import re
from typing import Any

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor as PptRGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches as PptInches
from pptx.util import Pt as PptPt

_PNG_DATA_URL_RE = re.compile(r"^data:image/png;base64,([A-Za-z0-9+/=\s]+)$")
_MAX_CHART_PNG_BYTES = 5 * 1024 * 1024


def decode_chart_png(data_url: str | None) -> bytes | None:
    """Safely decode a base64 PNG data URL up to 5 MB."""
    if not isinstance(data_url, str) or not data_url:
        return None
    m = _PNG_DATA_URL_RE.match(data_url.strip())
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except Exception:
        return None
    if not raw or len(raw) > _MAX_CHART_PNG_BYTES:
        return None
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    return raw


def _fit_image_box(
    png_bytes: bytes,
    max_width_in: float,
    max_height_in: float,
) -> tuple[float, float]:
    """Compute aspect-ratio-preserving image dimensions inside a bounding box."""
    try:
        with Image.open(io.BytesIO(png_bytes)) as img:
            w, h = img.size
        if w > 0 and h > 0:
            ratio = w / h
            target_w = max_width_in
            target_h = target_w / ratio
            if target_h > max_height_in:
                target_h = max_height_in
                target_w = target_h * ratio
            return target_w, target_h
    except Exception:
        pass
    return max_width_in, max_height_in


def build_report_docx(body: Any) -> bytes:
    """Render a multi-card MetricPilot report into a styled Word (.docx) document."""
    doc = Document()
    chart_images: dict[str, str] = dict(getattr(body, "chart_images", None) or {})

    title_p = doc.add_heading(str(body.title or "MetricPilot 分析报表"), level=0)
    for run in title_p.runs:
        run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    if body.subtitle:
        sub_p = doc.add_paragraph(str(body.subtitle))
        for run in sub_p.runs:
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    meta_parts: list[str] = []
    if body.kb_name:
        meta_parts.append(f"知识库：{body.kb_name}")
    if body.generated_at:
        meta_parts.append(f"生成时间：{body.generated_at}")
    if body.scope_note:
        meta_parts.append(f"统计口径：{body.scope_note}")
    if meta_parts:
        meta_p = doc.add_paragraph(" | ".join(meta_parts))
        for run in meta_p.runs:
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    if body.executive_summary:
        doc.add_heading("管理层综述", level=1)
        doc.add_paragraph(str(body.executive_summary))

    if body.key_findings:
        doc.add_heading("关键发现", level=1)
        for item in body.key_findings:
            doc.add_paragraph(str(item), style="List Bullet")

    if body.hypotheses:
        doc.add_heading("自主假设验证", level=1)
        for h in body.hypotheses:
            verdict = str(h.get("verdict") or "")
            hyp = str(h.get("hypothesis") or "")
            evidence = str(h.get("evidence_summary") or "")
            p = doc.add_paragraph(style="List Bullet")
            r1 = p.add_run(f"[{verdict}] {hyp}" if verdict else hyp)
            r1.bold = True
            if evidence:
                p.add_run(f" — {evidence}")

    for sec in body.sections:
        doc.add_heading(str(sec.title or "分析卡片"), level=1)

        if sec.kpis:
            kpi_table = doc.add_table(rows=1, cols=min(4, len(sec.kpis)))
            kpi_table.style = "Light Grid Accent 1"
            for idx, kpi in enumerate(sec.kpis[:4]):
                cell = kpi_table.cell(0, idx)
                cell.text = f"{kpi.get('label') or kpi.get('key') or ''}\n{kpi.get('value') or ''}"

        png_bytes = decode_chart_png(chart_images.get(sec.id)) if sec.id else None
        if png_bytes:
            w_in, _ = _fit_image_box(png_bytes, 6.2, 4.2)
            doc.add_picture(io.BytesIO(png_bytes), width=Inches(w_in))

        cols = list(sec.columns) or (list(sec.rows[0].keys()) if sec.rows else [])
        if cols and sec.rows:
            show_cols = cols[:8]
            show_rows = sec.rows[:15]
            table = doc.add_table(rows=1 + len(show_rows), cols=len(show_cols))
            table.style = "Light List Accent 1"
            for c_idx, col_name in enumerate(show_cols):
                table.cell(0, c_idx).text = str(col_name)
            for r_idx, row in enumerate(show_rows, start=1):
                for c_idx, col_name in enumerate(show_cols):
                    val = row.get(col_name)
                    table.cell(r_idx, c_idx).text = "" if val is None else str(val)
            if len(sec.rows) > len(show_rows):
                note_p = doc.add_paragraph(
                    f"（共 {len(sec.rows)} 行，Word 简报仅展示前 {len(show_rows)} 行，完整数据请导出 Excel）"
                )
                for run in note_p.runs:
                    run.font.size = Pt(8.5)
                    run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    if body.recommendations or body.action_items:
        doc.add_heading("行动建议", level=1)
        for rec in body.recommendations:
            doc.add_paragraph(str(rec), style="List Number")
        if not body.recommendations:
            for item in body.action_items:
                prio = str(item.get("priority") or "")
                title = str(item.get("title") or item.get("action") or "")
                detail = str(item.get("detail") or item.get("expected_impact") or "")
                line = f"[{prio}] {title}" if prio else title
                if detail:
                    line = f"{line} — {detail}"
                doc.add_paragraph(line, style="List Number")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _add_slide_header(slide: Any, title: str, subtitle: str = "") -> None:
    bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        PptInches(0),
        PptInches(0),
        PptInches(13.333),
        PptInches(0.12),
    )
    bar.fill.solid()
    bar.fill.fore_color.rgb = PptRGBColor(0x4F, 0x46, 0xE5)
    bar.line.fill.background()

    title_box = slide.shapes.add_textbox(
        PptInches(0.6), PptInches(0.35), PptInches(12.1), PptInches(0.65)
    )
    tf = title_box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = title
    p.font.size = PptPt(24)
    p.font.bold = True
    p.font.color.rgb = PptRGBColor(0x0F, 0x17, 0x2A)

    if subtitle:
        sub_box = slide.shapes.add_textbox(
            PptInches(0.6), PptInches(0.95), PptInches(12.1), PptInches(0.4)
        )
        stf = sub_box.text_frame
        stf.word_wrap = True
        sp = stf.paragraphs[0]
        sp.text = subtitle
        sp.font.size = PptPt(12)
        sp.font.color.rgb = PptRGBColor(0x64, 0x74, 0x8B)


def build_report_pptx(body: Any) -> bytes:
    """Render a multi-card MetricPilot report into a 16:9 PowerPoint (.pptx) deck."""
    prs = Presentation()
    prs.slide_width = PptInches(13.333)
    prs.slide_height = PptInches(7.5)
    blank = prs.slide_layouts[6]
    chart_images: dict[str, str] = dict(getattr(body, "chart_images", None) or {})

    # Slide 1: Cover
    cover = prs.slides.add_slide(blank)
    bg = cover.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        PptInches(0),
        PptInches(0),
        PptInches(13.333),
        PptInches(7.5),
    )
    bg.fill.solid()
    bg.fill.fore_color.rgb = PptRGBColor(0x1E, 0x1B, 0x4B)
    bg.line.fill.background()

    accent = cover.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        PptInches(0.9),
        PptInches(2.35),
        PptInches(1.1),
        PptInches(0.1),
    )
    accent.fill.solid()
    accent.fill.fore_color.rgb = PptRGBColor(0x81, 0x8C, 0xF8)
    accent.line.fill.background()

    t_box = cover.shapes.add_textbox(
        PptInches(0.9), PptInches(2.6), PptInches(11.5), PptInches(1.4)
    )
    ttf = t_box.text_frame
    ttf.word_wrap = True
    tp = ttf.paragraphs[0]
    tp.text = str(body.title or "MetricPilot 分析报表")
    tp.font.size = PptPt(40)
    tp.font.bold = True
    tp.font.color.rgb = PptRGBColor(0xFF, 0xFF, 0xFF)

    if body.subtitle:
        st_box = cover.shapes.add_textbox(
            PptInches(0.9), PptInches(4.0), PptInches(11.0), PptInches(0.8)
        )
        stf = st_box.text_frame
        stf.word_wrap = True
        sp = stf.paragraphs[0]
        sp.text = str(body.subtitle)
        sp.font.size = PptPt(18)
        sp.font.color.rgb = PptRGBColor(0xC7, 0xD2, 0xFE)

    meta_lines = [p for p in [body.kb_name, body.generated_at, body.scope_note] if p]
    if meta_lines:
        m_box = cover.shapes.add_textbox(
            PptInches(0.9), PptInches(5.6), PptInches(11.5), PptInches(0.8)
        )
        mtf = m_box.text_frame
        mtf.word_wrap = True
        mp = mtf.paragraphs[0]
        mp.text = "  |  ".join(str(x) for x in meta_lines)
        mp.font.size = PptPt(13)
        mp.font.color.rgb = PptRGBColor(0xA5, 0xB4, 0xFC)

    # Slide 2: Executive Summary & Key Findings
    if body.executive_summary or body.key_findings:
        slide = prs.slides.add_slide(blank)
        _add_slide_header(slide, "核心结论与关键发现", str(body.kb_name or ""))
        cur_y = 1.45
        if body.executive_summary:
            box = slide.shapes.add_textbox(
                PptInches(0.65), PptInches(cur_y), PptInches(12.0), PptInches(1.8)
            )
            tf = box.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.text = str(body.executive_summary)
            p.font.size = PptPt(16)
            p.font.color.rgb = PptRGBColor(0x1E, 0x29, 0x3B)
            cur_y += 2.0
        if body.key_findings:
            f_box = slide.shapes.add_textbox(
                PptInches(0.65), PptInches(cur_y), PptInches(12.0), PptInches(3.6)
            )
            ftf = f_box.text_frame
            ftf.word_wrap = True
            for i, finding in enumerate(body.key_findings[:6]):
                fp = ftf.paragraphs[0] if i == 0 else ftf.add_paragraph()
                fp.text = f"•  {finding}"
                fp.font.size = PptPt(14)
                fp.font.color.rgb = PptRGBColor(0x33, 0x41, 0x55)
                fp.space_after = PptPt(10)

    # Per-card slides
    for sec in body.sections:
        slide = prs.slides.add_slide(blank)
        _add_slide_header(slide, str(sec.title or "分析卡片"))

        png_bytes = decode_chart_png(chart_images.get(sec.id)) if sec.id else None
        if png_bytes:
            w_in, h_in = _fit_image_box(png_bytes, 11.8, 5.4)
            left_in = (13.333 - w_in) / 2
            top_in = 1.45 + (5.4 - h_in) / 2
            slide.shapes.add_picture(
                io.BytesIO(png_bytes),
                PptInches(left_in),
                PptInches(top_in),
                width=PptInches(w_in),
                height=PptInches(h_in),
            )
            continue

        if sec.kpis:
            kpis = sec.kpis[:4]
            gap = 0.35
            card_w = (12.1 - gap * (len(kpis) - 1)) / len(kpis)
            for idx, kpi in enumerate(kpis):
                x = 0.6 + idx * (card_w + gap)
                card = slide.shapes.add_shape(
                    MSO_SHAPE.ROUNDED_RECTANGLE,
                    PptInches(x),
                    PptInches(2.3),
                    PptInches(card_w),
                    PptInches(2.2),
                )
                card.fill.solid()
                card.fill.fore_color.rgb = PptRGBColor(0xF8, 0xFA, 0xFC)
                card.line.color.rgb = PptRGBColor(0xCB, 0xD5, 0xE1)

                k_box = slide.shapes.add_textbox(
                    PptInches(x + 0.25),
                    PptInches(2.65),
                    PptInches(card_w - 0.5),
                    PptInches(1.5),
                )
                ktf = k_box.text_frame
                ktf.word_wrap = True
                lp = ktf.paragraphs[0]
                lp.text = str(kpi.get("label") or kpi.get("key") or "")
                lp.font.size = PptPt(14)
                lp.font.color.rgb = PptRGBColor(0x64, 0x74, 0x8B)
                vp = ktf.add_paragraph()
                vp.text = str(kpi.get("value") or "")
                vp.font.size = PptPt(32)
                vp.font.bold = True
                vp.font.color.rgb = PptRGBColor(0x1E, 0x1B, 0x4B)
            continue

        cols = list(sec.columns) or (list(sec.rows[0].keys()) if sec.rows else [])
        if cols and sec.rows:
            show_cols = cols[:7]
            show_rows = sec.rows[:10]
            tbl_shape = slide.shapes.add_table(
                1 + len(show_rows),
                len(show_cols),
                PptInches(0.6),
                PptInches(1.5),
                PptInches(12.1),
                PptInches(min(5.2, 0.5 * (1 + len(show_rows)))),
            )
            tbl = tbl_shape.table
            for c_idx, col_name in enumerate(show_cols):
                cell = tbl.cell(0, c_idx)
                cell.text = str(col_name)
                for p in cell.text_frame.paragraphs:
                    p.font.size = PptPt(11)
                    p.font.bold = True
            for r_idx, row in enumerate(show_rows, start=1):
                for c_idx, col_name in enumerate(show_cols):
                    cell = tbl.cell(r_idx, c_idx)
                    val = row.get(col_name)
                    cell.text = "" if val is None else str(val)
                    for p in cell.text_frame.paragraphs:
                        p.font.size = PptPt(10)

    # Final Slide: Recommendations
    if body.recommendations or body.action_items:
        slide = prs.slides.add_slide(blank)
        _add_slide_header(slide, "行动建议与下一步")
        rec_box = slide.shapes.add_textbox(
            PptInches(0.65), PptInches(1.55), PptInches(12.0), PptInches(5.0)
        )
        rtf = rec_box.text_frame
        rtf.word_wrap = True
        items: list[str] = [str(r) for r in body.recommendations]
        if not items:
            for item in body.action_items:
                prio = str(item.get("priority") or "")
                t = str(item.get("title") or item.get("action") or "")
                d = str(item.get("detail") or item.get("expected_impact") or "")
                line = f"[{prio}] {t}" if prio else t
                items.append(f"{line} — {d}" if d else line)
        for i, rec in enumerate(items[:8]):
            rp = rtf.paragraphs[0] if i == 0 else rtf.add_paragraph()
            rp.text = f"{i + 1}.  {rec}"
            rp.font.size = PptPt(16)
            rp.font.color.rgb = PptRGBColor(0x1E, 0x29, 0x3B)
            rp.space_after = PptPt(14)

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _format_markdown_table(columns: list[str], rows: list[dict[str, Any]], max_rows: int = 25) -> str:
    if not columns or not rows:
        return ""
    safe_cols = [str(c) for c in columns[:10]]
    header = "| " + " | ".join(safe_cols) + " |"
    sep = "| " + " | ".join("---" for _ in safe_cols) + " |"
    lines = [header, sep]
    for row in rows[:max_rows]:
        cells = []
        for col in safe_cols:
            raw = row.get(col)
            txt = "" if raw is None else str(raw).replace("|", "\\|").replace("\n", " ")
            cells.append(txt[:80])
        lines.append("| " + " | ".join(cells) + " |")
    if len(rows) > max_rows:
        lines.append(f"\n*（共 {len(rows)} 行，仅预览前 {max_rows} 行）*")
    return "\n".join(lines)


def build_session_markdown(
    session_detail: dict[str, Any],
    *,
    include_sql: bool = True,
) -> str:
    """Export a multi-turn conversation session into a structured Markdown review doc."""
    title = str(session_detail.get("title") or "分析复盘记录").strip()
    kb_id = str(session_detail.get("knowledge_base_id") or "")
    updated_at = str(session_detail.get("updated_at") or session_detail.get("created_at") or "")
    messages = list(session_detail.get("messages") or [])

    lines = [f"# {title}", ""]
    meta_parts: list[str] = []
    if kb_id:
        meta_parts.append(f"知识库：`{kb_id}`")
    if updated_at:
        meta_parts.append(f"最后更新：{updated_at}")
    if meta_parts:
        lines.append(" | ".join(meta_parts))
        lines.append("")
    lines.append("---")
    lines.append("")

    turn_idx = 0
    for msg in messages:
        role = str(msg.get("role") or "")
        content = str(msg.get("content") or "").strip()
        payload = msg.get("payload") or {}
        if role == "user":
            turn_idx += 1
            lines.append(f"## Q{turn_idx}. {content or '（追问确认）'}")
            lines.append("")
            continue
        if role != "assistant":
            continue
        if content:
            lines.append(content)
            lines.append("")
        results = payload.get("results") or []
        for idx, res in enumerate(results):
            if not isinstance(res, dict):
                continue
            cols = list(res.get("columns") or [])
            rows = list(res.get("rows") or [])
            if cols and rows:
                lines.append(f"### 数据明细 #{idx + 1}（{len(rows)} 行）")
                lines.append("")
                lines.append(_format_markdown_table(cols, rows))
                lines.append("")
        if include_sql:
            sqls = payload.get("sqls") or []
            for idx, sql_item in enumerate(sqls):
                sql_text = (
                    str(sql_item.get("sql") if isinstance(sql_item, dict) else sql_item or "").strip()
                )
                if sql_text:
                    lines.append(f"<details><summary>SQL #{idx + 1}</summary>")
                    lines.append("")
                    lines.append("```sql")
                    lines.append(sql_text)
                    lines.append("```")
                    lines.append("</details>")
                    lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def build_session_docx(
    session_detail: dict[str, Any],
    *,
    include_sql: bool = True,
) -> bytes:
    """Export a multi-turn conversation session into a clean Word (.docx) review document."""
    doc = Document()
    title = str(session_detail.get("title") or "分析复盘记录").strip()
    kb_id = str(session_detail.get("knowledge_base_id") or "")
    updated_at = str(session_detail.get("updated_at") or session_detail.get("created_at") or "")
    messages = list(session_detail.get("messages") or [])

    title_p = doc.add_heading(title, level=0)
    for run in title_p.runs:
        run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    meta_parts: list[str] = []
    if kb_id:
        meta_parts.append(f"知识库：{kb_id}")
    if updated_at:
        meta_parts.append(f"更新时间：{updated_at}")
    if meta_parts:
        mp = doc.add_paragraph(" | ".join(meta_parts))
        for run in mp.runs:
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    turn_idx = 0
    for msg in messages:
        role = str(msg.get("role") or "")
        content = str(msg.get("content") or "").strip()
        payload = msg.get("payload") or {}
        if role == "user":
            turn_idx += 1
            doc.add_heading(f"Q{turn_idx}. {content or '（追问确认）'}", level=1)
            continue
        if role != "assistant":
            continue
        if content:
            for block in content.split("\n"):
                stripped = block.strip()
                if not stripped:
                    continue
                if stripped.startswith("## "):
                    doc.add_heading(stripped[3:].strip(), level=2)
                elif stripped.startswith("### "):
                    doc.add_heading(stripped[4:].strip(), level=3)
                elif stripped.startswith(("- ", "* ")):
                    doc.add_paragraph(stripped[2:].strip(), style="List Bullet")
                else:
                    p = doc.add_paragraph(stripped)
                    for run in p.runs:
                        run.font.size = Pt(10.5)
        results = payload.get("results") or []
        for idx, res in enumerate(results):
            if not isinstance(res, dict):
                continue
            cols = [str(c) for c in (res.get("columns") or [])][:8]
            rows = list(res.get("rows") or [])[:25]
            if not cols or not rows:
                continue
            cap = doc.add_paragraph(f"数据明细 #{idx + 1}（展示 {len(rows)} 行）")
            for run in cap.runs:
                run.bold = True
                run.font.size = Pt(9.5)
            tbl = doc.add_table(rows=len(rows) + 1, cols=len(cols))
            tbl.style = "Light Grid Accent 1"
            for c_idx, col_name in enumerate(cols):
                tbl.cell(0, c_idx).text = col_name
            for r_idx, row in enumerate(rows, start=1):
                for c_idx, col_name in enumerate(cols):
                    val = row.get(col_name)
                    tbl.cell(r_idx, c_idx).text = "" if val is None else str(val)[:60]
        if include_sql:
            sqls = payload.get("sqls") or []
            for idx, sql_item in enumerate(sqls):
                sql_text = (
                    str(sql_item.get("sql") if isinstance(sql_item, dict) else sql_item or "").strip()
                )
                if not sql_text:
                    continue
                sp = doc.add_paragraph()
                label_r = sp.add_run(f"SQL #{idx + 1}:\n")
                label_r.bold = True
                label_r.font.size = Pt(9)
                sql_r = sp.add_run(sql_text)
                sql_r.font.name = "Consolas"
                sql_r.font.size = Pt(8.5)
                sql_r.font.color.rgb = RGBColor(0x33, 0x41, 0x55)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
