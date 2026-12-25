"""Extract candidate business metric definitions from Markdown, TXT, PDF, or DOCX files."""

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from langchain_core.language_models.chat_models import BaseChatModel
from pypdf import PdfReader

from metric_pilot.datasources.file_parser import slugify_identifier

_SUPPORTED_EXTS = frozenset({".md", ".markdown", ".txt", ".pdf", ".docx"})
_MAX_TEXT_CHARS = 60_000
_MAX_PDF_PAGES = 60
_MAX_CANDIDATES = 50
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_SYNONYM_RE = re.compile(r"(?:同义词|别名|synonyms?)[:：]\s*(.+)", re.IGNORECASE)
_FORMULA_RE = re.compile(r"(?:公式|计算逻辑|计算方式|sql|表达式|formula)[:：]\s*(.+)", re.IGNORECASE)
_DEF_RE = re.compile(r"(?:定义|口径|说明|描述|含义|definition)[:：]\s*(.+)", re.IGNORECASE)
_CAVEAT_RE = re.compile(r"(?:注意|备注|剔除|过滤|caveats?|note)[:：]\s*(.+)", re.IGNORECASE)


def extract_text_from_document(filename: str, content: bytes) -> str:
    """Decode plain text from a metric specification document (.md/.txt/.pdf/.docx)."""
    ext = Path(filename or "").suffix.lower()
    if ext not in _SUPPORTED_EXTS:
        raise ValueError(
            f"不支持的文档格式：{ext or '未知'}（仅支持 .md / .markdown / .txt / .pdf / .docx）"
        )
    if not content:
        raise ValueError("上传的文档内容为空")

    text = ""
    if ext in {".md", ".markdown", ".txt"}:
        for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            text = content.decode("utf-8", errors="replace")
    elif ext == ".docx":
        text = _extract_docx_text(content)
    elif ext == ".pdf":
        text = _extract_pdf_text(content)

    cleaned = text.strip()
    if not cleaned:
        raise ValueError("未能从文档中提取到可读文本内容")
    return cleaned[:_MAX_TEXT_CHARS]


def _extract_docx_text(content: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except Exception as exc:
        raise ValueError(f"DOCX 文件解析失败：{exc}") from exc

    root = ET.fromstring(xml_bytes)
    lines: list[str] = []
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for elem in root.iter():
        if elem.tag == f"{w_ns}p":
            parts = [t.text for t in elem.iter(f"{w_ns}t") if t.text]
            line = "".join(parts).strip()
            if line:
                lines.append(line)
    return "\n".join(lines)


def _extract_pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = reader.pages[:_MAX_PDF_PAGES]
        chunks = [(page.extract_text() or "").strip() for page in pages]
    except Exception as exc:
        raise ValueError(f"PDF 文件解析失败：{exc}") from exc
    return "\n\n".join(c for c in chunks if c)


def _normalize_candidate(raw: dict[str, Any], idx: int) -> dict[str, Any] | None:
    display_name = str(raw.get("display_name") or raw.get("name") or "").strip()
    if not display_name:
        return None
    raw_code = str(raw.get("name") or display_name).strip()
    code = slugify_identifier(raw_code, prefix=f"metric_{idx + 1}")
    raw_syns = raw.get("synonyms")
    if isinstance(raw_syns, str):
        syns = [s.strip() for s in re.split(r"[,，、;/|]", raw_syns) if s.strip()]
    elif isinstance(raw_syns, list):
        syns = [str(s).strip() for s in raw_syns if str(s).strip()]
    else:
        syns = []
    return {
        "name": code,
        "display_name": display_name[:128],
        "business_definition": str(raw.get("business_definition") or "").strip()[:1000],
        "sql_expression": str(raw.get("sql_expression") or "").strip()[:1000],
        "synonyms": list(dict.fromkeys(syns))[:12],
        "caveats": str(raw.get("caveats") or "").strip()[:600],
    }


def _dedupe_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for idx, raw in enumerate(items):
        norm = _normalize_candidate(raw, idx)
        if norm is None or norm["name"] in seen:
            continue
        seen.add(norm["name"])
        result.append(norm)
        if len(result) >= _MAX_CANDIDATES:
            break
    return result


def extract_metrics_heuristic(text: str) -> list[dict[str, Any]]:
    """Deterministic fallback parser extracting metric blocks from structured docs."""
    candidates: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def _flush() -> None:
        if current and (
            current.get("sql_expression")
            or current.get("business_definition")
            or current.get("synonyms")
        ):
            candidates.append(current)

    for raw_line in text.splitlines():
        line = raw_line.strip().lstrip("-*•").strip()
        if not line:
            continue
        heading_match = _HEADING_RE.match(raw_line.strip())
        if heading_match:
            _flush()
            title = heading_match.group(2).strip()
            if len(title) <= 60:
                current = {
                    "display_name": title,
                    "name": title,
                    "business_definition": "",
                    "sql_expression": "",
                    "synonyms": [],
                    "caveats": "",
                }
            else:
                current = None
            continue

        if current is None:
            # Handle inline "指标名：公式/口径" rows
            if ("=" in line or "SUM(" in line.upper() or "COUNT(" in line.upper()) and (
                "：" in line or ":" in line
            ):
                sep = "：" if "：" in line else ":"
                head, tail = line.split(sep, 1)
                if 1 <= len(head.strip()) <= 32:
                    candidates.append(
                        {
                            "display_name": head.strip(),
                            "name": head.strip(),
                            "business_definition": tail.strip(),
                            "sql_expression": tail.strip(),
                            "synonyms": [],
                            "caveats": "",
                        }
                    )
            continue

        if m := _FORMULA_RE.match(line):
            current["sql_expression"] = m.group(1).strip().strip("`")
        elif m := _SYNONYM_RE.match(line):
            current["synonyms"] = [
                s.strip() for s in re.split(r"[,，、;/|]", m.group(1)) if s.strip()
            ]
        elif m := _DEF_RE.match(line):
            current["business_definition"] = m.group(1).strip()
        elif m := _CAVEAT_RE.match(line):
            current["caveats"] = m.group(1).strip()
        elif not current["business_definition"] and len(line) <= 240:
            current["business_definition"] = line

    _flush()
    return _dedupe_candidates(candidates)


def _format_catalog_brief(catalog: dict[str, Any]) -> str:
    lines: list[str] = []
    for tbl in (catalog.get("tables") or [])[:15]:
        tname = tbl.get("name", "")
        cols = [
            f"{c.get('name')}({c.get('description') or c.get('data_type', '')})"
            for c in (tbl.get("columns") or [])[:25]
        ]
        lines.append(f"- 表 `{tname}`: " + ", ".join(cols))
    return "\n".join(lines) or "（暂无表结构信息）"


def _parse_llm_json_array(raw_text: str) -> list[dict[str, Any]]:
    text = (raw_text or "").strip()
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
    except Exception:
        start = text.find("[")
        end = text.rfind("]")
        if start < 0 or end <= start:
            return []
        try:
            parsed = json.loads(text[start : end + 1])
        except Exception:
            return []
    if isinstance(parsed, dict) and isinstance(parsed.get("metrics"), list):
        return [item for item in parsed["metrics"] if isinstance(item, dict)]
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return []


async def extract_candidate_metrics_from_text(
    text: str,
    catalog: dict[str, Any],
    llm: BaseChatModel | None = None,
) -> list[dict[str, Any]]:
    """Extract schema-aligned candidate metric definitions using LLM with heuristic fallback."""
    if llm is not None:
        schema_brief = _format_catalog_brief(catalog)
        prompt = (
            "你是资深数据治理专家。请阅读下面的《业务指标口径说明文档》，结合当前知识库表结构，"
            "提取所有业务指标并输出严格 JSON 数组（不要输出多余解释）。\n"
            "每个元素字段：\n"
            "- name: 英文下划线编码（如 gmv_net）\n"
            "- display_name: 中文指标名称\n"
            "- business_definition: 业务口径定义\n"
            "- sql_expression: 尽量对齐下方表字段的 SQL 聚合表达式（如 SUM(gmv)），无法对齐时可写计算公式\n"
            "- synonyms: 中文/英文同义词字符串数组\n"
            "- caveats: 注意事项或过滤条件\n\n"
            f"【当前知识库表结构】\n{schema_brief}\n\n"
            f"【文档内容】\n{text[:20000]}"
        )
        try:
            resp = await llm.ainvoke(prompt)
            content = resp.content if isinstance(resp.content, str) else str(resp.content)
            llm_items = _parse_llm_json_array(content)
            deduped = _dedupe_candidates(llm_items)
            if deduped:
                return deduped
        except Exception:
            pass

    return extract_metrics_heuristic(text)
