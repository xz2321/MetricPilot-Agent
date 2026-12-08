"""Data profiling and automatic foreign-key join recommendation."""

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from metric_pilot.datasources.file_parser import ParsedSheet

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?")
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?\d+\.\d+$")


class ColumnProfile(BaseModel):
    """Profiled column metadata and semantic review fields."""

    name: str
    original_name: str = ""
    data_type: str = "text"
    role: Literal["pk", "fk", "time", "measure", "dimension"] = "dimension"
    description: str = ""
    aliases: list[str] = Field(default_factory=list)
    sample_values: list[Any] = Field(default_factory=list)
    cardinality: int = 0
    null_ratio: float = 0.0
    is_enum_indexed: bool = False
    enum_values: list[str] = Field(default_factory=list)
    references_column_id: str | None = None


class TableProfile(BaseModel):
    """Profiled table metadata and column collection."""

    name: str
    source_name: str = ""
    role: Literal["fact", "dimension"] = "fact"
    description: str = ""
    row_count: int = 0
    time_column: str | None = None
    min_date: str | None = None
    max_date: str | None = None
    managed_upload: bool = False
    columns: list[ColumnProfile] = Field(default_factory=list)


class SuggestedJoin(BaseModel):
    """Candidate foreign-key relationship across tables."""

    from_column: str
    to_column: str
    reason: str = ""


def _is_leading_zero_code(raw: str) -> bool:
    stripped = raw.lstrip("+-")
    return len(stripped) > 1 and stripped.startswith("0")


def infer_pg_type(values: list[Any]) -> str:
    """Infer a safe PostgreSQL column type from sample cell values."""
    non_null = [v for v in values if v is not None and str(v).strip() != ""]
    if not non_null:
        return "text"

    sample = non_null[:500]
    if all(isinstance(v, bool) or str(v).strip().lower() in {"true", "false"} for v in sample):
        return "boolean"

    if all(isinstance(v, datetime) for v in sample):
        return "timestamp"
    if all(isinstance(v, date) and not isinstance(v, datetime) for v in sample):
        return "date"

    if all(
        (isinstance(v, int) and not isinstance(v, bool))
        or (isinstance(v, str) and _INT_RE.match(v.strip()) and not _is_leading_zero_code(v.strip()))
        for v in sample
    ):
        return "bigint"

    if all(
        (isinstance(v, (int, float)) and not isinstance(v, bool))
        or (
            isinstance(v, str)
            and (_INT_RE.match(v.strip()) or _FLOAT_RE.match(v.strip()))
            and not _is_leading_zero_code(v.strip())
        )
        for v in sample
    ):
        return "numeric(18,4)"

    if all(
        (isinstance(v, date) and not isinstance(v, datetime))
        or (isinstance(v, str) and _DATE_RE.match(v.strip()))
        for v in sample
    ):
        return "date"

    if all(
        isinstance(v, (date, datetime))
        or (isinstance(v, str) and (_DATE_RE.match(v.strip()) or _DATETIME_RE.match(v.strip())))
        for v in sample
    ):
        return "timestamp"

    return "text"


def _to_iso_date_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if len(text) >= 10 and _DATE_RE.match(text[:10]):
        return text[:10]
    return None


def profile_parsed_sheet(sheet: ParsedSheet, physical_table_name: str) -> TableProfile:
    """Compute column types, cardinality, null ratios, date bounds, and initial roles."""
    row_count = len(sheet.rows)
    columns: list[ColumnProfile] = []
    time_column: str | None = None
    min_date: str | None = None
    max_date: str | None = None
    has_measure = False

    for col_idx, col_name in enumerate(sheet.column_names):
        orig_name = (
            sheet.original_headers[col_idx]
            if col_idx < len(sheet.original_headers)
            else col_name
        )
        col_vals = [row[col_idx] for row in sheet.rows]
        non_null = [v for v in col_vals if v is not None]
        null_ratio = round((row_count - len(non_null)) / max(row_count, 1), 4)
        pg_type = infer_pg_type(non_null)

        distinct_vals = list(dict.fromkeys(str(v) if isinstance(v, (date, datetime)) else v for v in non_null))
        cardinality = len(distinct_vals)

        if pg_type in {"date", "timestamp"}:
            role: Literal["pk", "fk", "time", "measure", "dimension"] = "time"
            date_strs = [d for d in (_to_iso_date_str(v) for v in non_null) if d is not None]
            if date_strs and time_column is None:
                time_column = col_name
                min_date = min(date_strs)
                max_date = max(date_strs)
        elif pg_type in {"bigint", "numeric(18,4)"}:
            if (col_name == "id" or col_name.endswith("_id")) and cardinality == row_count > 0:
                role = "pk"
            elif col_name.endswith("_id"):
                role = "fk"
            else:
                role = "measure"
                has_measure = True
        else:
            if (col_name == "id" or col_name.endswith("_id")) and cardinality == row_count > 0:
                role = "pk"
            elif col_name.endswith("_id"):
                role = "fk"
            else:
                role = "dimension"

        is_enum = pg_type == "text" and role == "dimension" and 2 <= cardinality <= 500
        enum_vals = [str(v) for v in distinct_vals[:500]] if is_enum else []
        aliases = [orig_name] if orig_name and orig_name != col_name else []

        columns.append(
            ColumnProfile(
                name=col_name,
                original_name=orig_name,
                data_type=pg_type,
                role=role,
                description=orig_name or col_name,
                aliases=aliases,
                sample_values=distinct_vals[:8],
                cardinality=cardinality,
                null_ratio=null_ratio,
                is_enum_indexed=is_enum,
                enum_values=enum_vals,
                references_column_id=None,
            )
        )

    table_role: Literal["fact", "dimension"] = (
        "fact" if (has_measure or time_column is not None or row_count >= 50) else "dimension"
    )
    return TableProfile(
        name=physical_table_name,
        source_name=sheet.sheet_name,
        role=table_role,
        description=f"由 {sheet.sheet_name} 导入的数据表（共 {row_count} 行）",
        row_count=row_count,
        time_column=time_column,
        min_date=min_date,
        max_date=max_date,
        columns=columns,
    )


def recommend_joins(tables: list[TableProfile]) -> list[SuggestedJoin]:
    """Recommend foreign-key joins across tables sharing key/ID column names."""
    if len(tables) < 2:
        return []

    pk_candidates: dict[str, tuple[str, str]] = {}
    for table in tables:
        for col in table.columns:
            if col.role == "pk" or (
                col.name.endswith("_id") and col.cardinality == table.row_count > 0
            ):
                pk_candidates.setdefault(col.name, (table.name, col.name))

    suggestions: list[SuggestedJoin] = []
    seen: set[tuple[str, str]] = set()
    for table in tables:
        for col in table.columns:
            if col.name not in pk_candidates:
                continue
            target_table, target_col = pk_candidates[col.name]
            if target_table == table.name:
                continue
            from_id = f"{table.name}.{col.name}"
            to_id = f"{target_table}.{target_col}"
            if (from_id, to_id) in seen:
                continue
            seen.add((from_id, to_id))
            if col.references_column_id is None:
                col.references_column_id = to_id
                if col.role == "dimension":
                    col.role = "fk"
            suggestions.append(
                SuggestedJoin(
                    from_column=from_id,
                    to_column=to_id,
                    reason=f"共享主键/外键列名 `{col.name}`",
                )
            )

    return suggestions
