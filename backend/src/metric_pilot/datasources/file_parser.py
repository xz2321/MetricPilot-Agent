"""Multi-sheet Excel (.xlsx) and auto-encoding CSV (.csv) parser."""

import csv
import re
from dataclasses import dataclass
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

import openpyxl
from pypinyin import lazy_pinyin

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_ROWS_PER_SHEET = 200_000

_NON_ALNUM_RE = re.compile(r"[^a-z0-9_]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")


@dataclass
class ParsedSheet:
    """Normalized tabular payload extracted from an uploaded CSV or Excel sheet."""

    sheet_name: str
    suggested_table_name: str
    original_headers: list[str]
    column_names: list[str]
    rows: list[list[Any]]
    encoding: str
    row_count: int


def slugify_identifier(text: str, *, prefix: str = "col", max_len: int = 48) -> str:
    """Transliterate Chinese/Unicode labels into safe lowercase SQL identifiers."""
    cleaned = text.strip()
    if not cleaned:
        return f"{prefix}_1"

    parts = lazy_pinyin(cleaned)
    joined = "_".join(part for part in parts if part)
    normalized = _NON_ALNUM_RE.sub("_", joined.lower())
    normalized = _MULTI_UNDERSCORE_RE.sub("_", normalized).strip("_")

    if not normalized:
        return f"{prefix}_1"
    if normalized[0].isdigit():
        normalized = f"{prefix}_{normalized}"

    return normalized[:max_len].rstrip("_") or f"{prefix}_1"


def deduplicate_identifiers(names: list[str], *, prefix: str = "col") -> list[str]:
    """Ensure every SQL column/table identifier in a list is unique."""
    seen: set[str] = set()
    result: list[str] = []
    for idx, raw in enumerate(names, start=1):
        base = slugify_identifier(raw, prefix=f"{prefix}_{idx}")
        candidate = base
        suffix = 2
        while candidate in seen:
            tail = f"_{suffix}"
            candidate = f"{base[: 48 - len(tail)]}{tail}"
            suffix += 1
        seen.add(candidate)
        result.append(candidate)
    return result


def detect_csv_encoding(raw_bytes: bytes) -> str:
    """Detect encoding among UTF-8-SIG, UTF-8, GB18030, GBK, and Latin-1."""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            raw_bytes.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin-1"


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped != "" else None
    return value


def parse_csv_bytes(raw_bytes: bytes, filename: str) -> list[ParsedSheet]:
    """Parse a CSV byte payload into a single ParsedSheet."""
    encoding = detect_csv_encoding(raw_bytes)
    text = raw_bytes.decode(encoding)
    reader = csv.reader(StringIO(text))

    all_rows = [
        [_normalize_cell(cell) for cell in row]
        for row in reader
        if any(_normalize_cell(cell) is not None for cell in row)
    ]
    if len(all_rows) < 2:
        raise ValueError("CSV 文件至少需要包含表头行和一行数据")

    raw_headers = [
        str(h).strip() if h is not None and str(h).strip() else f"column_{idx}"
        for idx, h in enumerate(all_rows[0], start=1)
    ]
    col_names = deduplicate_identifiers(raw_headers, prefix="col")
    width = len(col_names)

    data_rows: list[list[Any]] = []
    for raw_row in all_rows[1 : MAX_ROWS_PER_SHEET + 1]:
        padded = list(raw_row[:width])
        if len(padded) < width:
            padded.extend([None] * (width - len(padded)))
        if any(cell is not None for cell in padded):
            data_rows.append(padded)

    if not data_rows:
        raise ValueError("CSV 文件不包含有效数据行")

    stem = Path(filename).stem
    return [
        ParsedSheet(
            sheet_name=stem or "sheet1",
            suggested_table_name=slugify_identifier(stem or "uploaded_table", prefix="tbl"),
            original_headers=raw_headers,
            column_names=col_names,
            rows=data_rows,
            encoding=encoding,
            row_count=len(data_rows),
        )
    ]


def parse_xlsx_bytes(raw_bytes: bytes, filename: str) -> list[ParsedSheet]:
    """Parse an Excel .xlsx workbook into one ParsedSheet per non-empty worksheet."""
    wb = openpyxl.load_workbook(BytesIO(raw_bytes), read_only=True, data_only=True)
    sheets: list[ParsedSheet] = []
    stem = Path(filename).stem

    try:
        for ws in wb.worksheets:
            raw_iter = ws.iter_rows(values_only=True)
            header_row: list[Any] | None = None
            for row in raw_iter:
                normalized = [_normalize_cell(c) for c in row]
                if any(c is not None for c in normalized):
                    header_row = normalized
                    break

            if header_row is None:
                continue

            # Trim trailing empty header columns
            while header_row and header_row[-1] is None:
                header_row.pop()
            if not header_row:
                continue

            raw_headers = [
                str(h).strip() if h is not None and str(h).strip() else f"column_{idx}"
                for idx, h in enumerate(header_row, start=1)
            ]
            col_names = deduplicate_identifiers(raw_headers, prefix="col")
            width = len(col_names)

            data_rows: list[list[Any]] = []
            for row in raw_iter:
                if len(data_rows) >= MAX_ROWS_PER_SHEET:
                    break
                cells = [_normalize_cell(c) for c in row[:width]]
                if len(cells) < width:
                    cells.extend([None] * (width - len(cells)))
                if any(c is not None for c in cells):
                    data_rows.append(cells)

            if not data_rows:
                continue

            base_name = (
                f"{stem}_{ws.title}" if len(wb.worksheets) > 1 else (stem or ws.title)
            )
            sheets.append(
                ParsedSheet(
                    sheet_name=ws.title,
                    suggested_table_name=slugify_identifier(base_name, prefix="tbl"),
                    original_headers=raw_headers,
                    column_names=col_names,
                    rows=data_rows,
                    encoding="xlsx",
                    row_count=len(data_rows),
                )
            )
    finally:
        wb.close()

    if not sheets:
        raise ValueError("Excel 文件中未找到包含有效数据的工作表")
    return sheets


def parse_uploaded_file(filename: str, content: bytes) -> list[ParsedSheet]:
    """Validate uploaded .xlsx or .csv payload and parse all sheets."""
    if not content:
        raise ValueError("上传文件内容为空")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("上传文件大小不能超过 50 MB")

    ext = Path(filename).suffix.lower()
    if ext == ".csv":
        return parse_csv_bytes(content, filename)
    if ext == ".xlsx":
        return parse_xlsx_bytes(content, filename)
    raise ValueError("仅支持 .xlsx 或 .csv 格式的数据文件")
