"""Global report filter option discovery and sqlglot AST filter injection."""

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlglot import exp, parse_one
from sqlglot.optimizer.scope import traverse_scope

from metric_pilot.db.models import ColumnMetaModel, EnumValueIndexModel, TableMetaModel

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_NAME_HINTS = ("_date", "_at", "_time", "date", "dt")


def _sg_dialect(dialect: str) -> str:
    d = (dialect or "postgres").strip().lower()
    if d == "mssql":
        return "tsql"
    if d in {"mysql", "starrocks", "doris", "clickhouse"}:
        return d
    return "postgres"


def _is_date_column(name: str, data_type: str) -> bool:
    dt = (data_type or "").lower()
    low = (name or "").lower()
    if "date" in dt or "time" in dt:
        return True
    return any(low == h or low.endswith(h) for h in _DATE_NAME_HINTS)


async def get_kb_filter_options(session: AsyncSession, kb_id: str) -> dict[str, Any]:
    """Return available date columns and low-cardinality dimensions for a knowledge base."""
    tables = (
        await session.execute(select(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id))
    ).scalars().all()
    cols = (
        await session.execute(
            select(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id)
        )
    ).scalars().all()
    table_by_id = {t.id: t.name for t in tables}

    enum_values_by_col: dict[str, list[str]] = {}
    try:
        enum_rows = (
            await session.execute(
                select(EnumValueIndexModel).where(EnumValueIndexModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()
        for er in enum_rows:
            cid = getattr(er, "column_id", None)
            val = str(getattr(er, "value_text", "") or "").strip()
            if cid and val:
                bucket = enum_values_by_col.setdefault(cid, [])
                if val not in bucket and len(bucket) < 30:
                    bucket.append(val)
    except Exception:
        enum_values_by_col = {}

    date_map: dict[str, dict[str, Any]] = {}
    dim_map: dict[str, dict[str, Any]] = {}

    for col in cols:
        cname = col.name
        ckey = cname.lower()
        tname = table_by_id.get(col.table_id, "")
        label = (col.description or cname).strip()
        if _is_date_column(cname, col.data_type):
            entry = date_map.setdefault(
                ckey,
                {
                    "column": cname,
                    "label": label,
                    "tables": [],
                    "min_value": getattr(col, "min_date", None),
                    "max_value": getattr(col, "max_date", None),
                },
            )
            if tname and tname not in entry["tables"]:
                entry["tables"].append(tname)
        else:
            vals = list(enum_values_by_col.get(col.id, []))
            if not vals and getattr(col, "is_enum_indexed", False):
                raw_samples = getattr(col, "sample_values", None) or []
                vals = list(dict.fromkeys(str(v).strip() for v in raw_samples if str(v).strip()))
            if vals and len(vals) <= 30:
                entry = dim_map.setdefault(
                    ckey,
                    {
                        "column": cname,
                        "label": label,
                        "tables": [],
                        "values": [],
                    },
                )
                if tname and tname not in entry["tables"]:
                    entry["tables"].append(tname)
                for v in vals:
                    if v not in entry["values"] and len(entry["values"]) < 30:
                        entry["values"].append(v)

    return {
        "knowledge_base_id": kb_id,
        "date_columns": list(date_map.values())[:6],
        "dimension_columns": list(dim_map.values())[:8],
    }


def sanitize_filter_options_for_policies(
    opts: dict[str, Any],
    *,
    rls_rules: list[Any],
    mask_rules: list[Any],
) -> dict[str, Any]:
    """Strip masked columns and intersect RLS allowed values from filter-option samples."""
    if not rls_rules and not mask_rules:
        return opts

    sanitized_dims: list[dict[str, Any]] = []
    for entry in opts.get("dimension_columns") or []:
        cname = str(entry.get("column") or "").strip().lower()
        entry_tables = {
            str(t).strip().lower() for t in (entry.get("tables") or []) if str(t).strip()
        }

        is_masked = any(
            (getattr(rule, "column_name", "") or "").strip().lower() == cname
            and (
                not (getattr(rule, "table_name", "") or "").strip()
                or (getattr(rule, "table_name", "") or "").strip().lower() in entry_tables
            )
            for rule in mask_rules
        )
        if is_masked:
            continue

        values = [str(v) for v in (entry.get("values") or [])]
        matching_rls = [
            rule
            for rule in rls_rules
            if (getattr(rule, "column_name", "") or "").strip().lower() == cname
            and (
                not (getattr(rule, "table_name", "") or "").strip()
                or (getattr(rule, "table_name", "") or "").strip().lower() in entry_tables
            )
        ]
        if matching_rls:
            allowed_intersection: set[str] | None = None
            for rule in matching_rls:
                rule_vals = {
                    str(v).strip()
                    for v in (getattr(rule, "allowed_values", ()) or ())
                    if str(v).strip()
                }
                if allowed_intersection is None:
                    allowed_intersection = rule_vals
                else:
                    allowed_intersection &= rule_vals
            if allowed_intersection is not None:
                values = [v for v in values if v.strip() in allowed_intersection]
            if not values:
                continue

        sanitized_dims.append({**entry, "values": values})

    return {
        **opts,
        "dimension_columns": sanitized_dims,
    }


def apply_report_filters_to_sql(
    sql: str,
    *,
    dialect: str = "postgres",
    table_columns: dict[str, set[str]],
    date_start: str | None = None,
    date_end: str | None = None,
    date_column: str | None = None,
    dimension_filters: list[dict[str, str]] | None = None,
    candidate_date_columns: list[str] | None = None,
) -> tuple[str, bool]:
    """Inject validated global date and dimension filters into matching SELECT scopes via AST."""
    clean_start = (date_start or "").strip()
    clean_end = (date_end or "").strip()
    if clean_start and not _ISO_DATE_RE.match(clean_start):
        raise ValueError("开始日期格式须为 YYYY-MM-DD")
    if clean_end and not _ISO_DATE_RE.match(clean_end):
        raise ValueError("结束日期格式须为 YYYY-MM-DD")

    dim_items = [
        (str(item.get("column") or "").strip(), str(item.get("value") or "").strip())
        for item in (dimension_filters or [])
        if str(item.get("column") or "").strip() and str(item.get("value") or "").strip()
    ]
    if not clean_start and not clean_end and not dim_items:
        return sql, False
    if not (sql or "").strip():
        return sql, False

    sg_dialect = _sg_dialect(dialect)
    try:
        stmt = parse_one(sql, read=sg_dialect)
    except Exception:
        return sql, False

    date_candidates = [c.lower() for c in (candidate_date_columns or []) if c]
    explicit_date_col = (date_column or "").strip().lower()
    applied = False

    norm_table_cols = {
        tbl.strip().lower(): {c.strip().lower() for c in cols}
        for tbl, cols in table_columns.items()
    }

    for scope in traverse_scope(stmt):
        select_expr = scope.expression
        if not isinstance(select_expr, exp.Select):
            continue
        predicates: list[exp.Expression] = []
        date_applied_in_scope = False

        for alias_or_name, source in scope.selected_sources.values():
            if not isinstance(source, exp.Table):
                continue
            real_table = (source.name or "").strip().lower()
            cols = norm_table_cols.get(real_table)
            if not cols:
                continue
            qualifier = source.alias_or_name or alias_or_name or source.name

            if (clean_start or clean_end) and not date_applied_in_scope:
                chosen_date_col: str | None = None
                if explicit_date_col and explicit_date_col in cols:
                    chosen_date_col = explicit_date_col
                else:
                    for cand in date_candidates:
                        if cand in cols:
                            chosen_date_col = cand
                            break
                    if chosen_date_col is None:
                        for cname in sorted(cols):
                            if any(cname == h or cname.endswith(h) for h in _DATE_NAME_HINTS):
                                chosen_date_col = cname
                                break
                if chosen_date_col:
                    col_expr = (
                        exp.column(chosen_date_col, table=qualifier)
                        if qualifier
                        else exp.column(chosen_date_col)
                    )
                    if clean_start:
                        predicates.append(
                            exp.GTE(this=col_expr.copy(), expression=exp.Literal.string(clean_start))
                        )
                    if clean_end:
                        predicates.append(
                            exp.LTE(this=col_expr.copy(), expression=exp.Literal.string(clean_end))
                        )
                    date_applied_in_scope = True

            for dim_col, dim_val in dim_items:
                if dim_col.lower() in cols:
                    col_expr = (
                        exp.column(dim_col.lower(), table=qualifier)
                        if qualifier
                        else exp.column(dim_col.lower())
                    )
                    predicates.append(
                        exp.EQ(this=col_expr, expression=exp.Literal.string(dim_val))
                    )

        if predicates:
            combined = predicates[0]
            for pred in predicates[1:]:
                combined = exp.and_(combined, pred)
            existing_where = select_expr.args.get("where")
            if isinstance(existing_where, exp.Where) and existing_where.this is not None:
                existing_where.set("this", exp.and_(exp.paren(existing_where.this), combined))
            else:
                select_expr.set("where", exp.Where(this=combined))
            applied = True

    if not applied:
        return sql, False
    return stmt.sql(dialect=sg_dialect), True
