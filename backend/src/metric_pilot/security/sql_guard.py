"""Multi-dialect AST SQL validator and row-limit rewriter."""

import re
from dataclasses import dataclass
from typing import Literal

from sqlglot import exp, parse
from sqlglot.errors import ParseError
from sqlglot.optimizer.scope import traverse_scope

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")

_BLOCKED_FUNCTIONS = frozenset(
    {
        "PG_SLEEP",
        "PG_READ_FILE",
        "PG_READ_BINARY_FILE",
        "PG_LS_DIR",
        "PG_STAT_FILE",
        "PG_TERMINATE_BACKEND",
        "PG_CANCEL_BACKEND",
        "PG_ADVISORY_LOCK",
        "DBLINK",
        "DBLINK_EXEC",
        "DBLINK_CONNECT",
        "LO_IMPORT",
        "LO_EXPORT",
        "LOAD_FILE",
        "SLEEP",
        "BENCHMARK",
        "GET_LOCK",
        "RELEASE_LOCK",
        "SYS_EXEC",
        "XP_CMDSHELL",
        "SP_CONFIGURE",
        "OPENROWSET",
        "OPENQUERY",
        "OPENDATASOURCE",
        "URL",
        "FILE",
        "S3",
        "REMOTE",
        "REMOTE_SECURE",
        "HDFS",
        "MYSQL",
        "POSTGRESQL",
    }
)

_DISALLOWED_AST_TYPES = tuple(
    cls
    for cls in (
        getattr(exp, "DML", None),
        getattr(exp, "DDL", None),
        getattr(exp, "Command", None),
        getattr(exp, "Into", None),
        getattr(exp, "Lock", None),
        getattr(exp, "Transaction", None),
        getattr(exp, "Set", None),
        getattr(exp, "Copy", None),
        getattr(exp, "Pragma", None),
        getattr(exp, "Grant", None),
        getattr(exp, "Revoke", None),
        getattr(exp, "Create", None),
        getattr(exp, "Drop", None),
        getattr(exp, "Insert", None),
        getattr(exp, "Update", None),
        getattr(exp, "Delete", None),
        getattr(exp, "Merge", None),
        getattr(exp, "Alter", None),
    )
    if cls is not None
)


class SqlGuardError(ValueError):
    """Raised when generated SQL violates read-only or scope security rules."""


@dataclass(frozen=True)
class SqlValidationResult:
    """Validated and row-capped SQL ready for EXPLAIN/execution."""

    sql: str
    effective_limit: int
    check_truncation: bool
    referenced_tables: list[str]


def validate_identifier(name: str) -> str:
    """Validate a SQL identifier against strict safe characters."""
    if not _IDENTIFIER_PATTERN.fullmatch(name):
        raise SqlGuardError(f"非法 SQL 标识符: {name!r}")
    return name


def _extract_limit_int(limit_node: exp.Limit | None) -> int | None:
    if limit_node is None or limit_node.expression is None:
        return None
    expr = limit_node.expression
    if isinstance(expr, exp.Literal) and expr.is_int:
        value = int(expr.this)
        if value < 0:
            raise SqlGuardError("LIMIT 不能为负数")
        return value
    return None


def _to_sqlglot_dialect(dialect: str) -> str:
    d = (dialect or "postgres").strip().lower()
    if d == "mssql":
        return "tsql"
    if d in {"postgres", "mysql", "starrocks", "doris", "clickhouse"}:
        return d
    return "postgres"


def validate_and_rewrite_sql(
    sql: str,
    *,
    dialect: Literal["postgres", "mysql", "starrocks", "doris", "clickhouse", "mssql"],
    allowed_tables: set[str],
    allowed_schema: str = "dw",
    max_rows: int = 1000,
) -> SqlValidationResult:
    """Validate single-statement read-only SQL, enforce table/schema scope, and cap LIMIT."""
    if not sql or not sql.strip():
        raise SqlGuardError("SQL 不能为空")
    if max_rows <= 0:
        raise ValueError("max_rows must be positive")

    sg_dialect = _to_sqlglot_dialect(dialect)
    try:
        statements = parse(sql, read=sg_dialect)
    except ParseError as exc:
        raise SqlGuardError(f"SQL 语法解析失败: {exc}") from exc

    if (
        len(statements) != 1
        or statements[0] is None
        or not isinstance(statements[0], (exp.Select, exp.SetOperation))
    ):
        raise SqlGuardError("仅允许执行单条 SELECT 查询语句")

    stmt = statements[0]
    for node in stmt.walk():
        if isinstance(node, _DISALLOWED_AST_TYPES):
            raise SqlGuardError("禁止执行写入、DDL、锁表或导出类操作")
        if isinstance(node, exp.Anonymous):
            if node.name.upper() in _BLOCKED_FUNCTIONS:
                raise SqlGuardError(f"禁止调用受限函数: {node.name}")
        elif isinstance(node, exp.Func):
            if node.sql_name().upper() in _BLOCKED_FUNCTIONS:
                raise SqlGuardError(f"禁止调用受限函数: {node.sql_name()}")

    allowed_table_lookup = {name.lower(): name for name in allowed_tables}
    allowed_schema_lower = allowed_schema.lower()
    referenced: list[str] = []
    seen_tables: set[str] = set()

    for scope in traverse_scope(stmt):
        for _, source in scope.selected_sources.values():
            if not isinstance(source, exp.Table):
                continue
            if not isinstance(source.this, exp.Identifier):
                raise SqlGuardError("禁止使用动态表源")
            if source.catalog:
                raise SqlGuardError("禁止跨库 catalog 引用")
            if source.db and source.db.lower() != allowed_schema_lower:
                raise SqlGuardError(f"仅允许访问 {allowed_schema} schema 下的业务表")

            table_lower = source.name.lower()
            if table_lower not in allowed_table_lookup:
                raise SqlGuardError(f"表 {source.name!r} 不在当前知识库允许范围内")

            canonical_name = allowed_table_lookup[table_lower]
            if canonical_name not in seen_tables:
                seen_tables.add(canonical_name)
                referenced.append(canonical_name)

    if not referenced:
        raise SqlGuardError("查询必须至少引用一张受允许的数据表")

    requested_limit = _extract_limit_int(stmt.args.get("limit"))
    if requested_limit is None or requested_limit > max_rows:
        effective_limit = max_rows
        check_truncation = True
        stmt.set("limit", exp.Limit(expression=exp.Literal.number(max_rows + 1)))
    else:
        effective_limit = requested_limit
        check_truncation = False

    rewritten_sql = stmt.sql(dialect=sg_dialect)
    return SqlValidationResult(
        sql=rewritten_sql,
        effective_limit=effective_limit,
        check_truncation=check_truncation,
        referenced_tables=referenced,
    )


def build_safe_probe_sql(
    table_name: str,
    column_name: str,
    *,
    dialect: Literal["postgres", "mysql"],
    row_count: int = 0,
    pattern_count: int = 1,
    sample_threshold: int = 50_000,
    sample_rows: int = 10_000,
    limit: int = 8,
) -> str:
    """Build a strictly parameterized read-only DISTINCT probe query with large-table sampling."""
    safe_tbl = validate_identifier(table_name)
    safe_col = validate_identifier(column_name)
    count = max(1, min(int(pattern_count), 6))
    safe_limit = max(1, min(int(limit), 20))
    safe_sample = max(100, min(int(sample_rows), 50_000))

    if dialect == "mysql":
        q_tbl = f"`{safe_tbl}`"
        q_col = f"`{safe_col}`"
        cast_col = f"CAST({q_col} AS CHAR)"
        op = "LIKE"
    else:
        q_tbl = f'"{safe_tbl}"'
        q_col = f'"{safe_col}"'
        cast_col = f"CAST({q_col} AS TEXT)"
        op = "ILIKE"

    where_clause = " OR ".join(f"{cast_col} {op} :p{i}" for i in range(count))
    if row_count > sample_threshold:
        source = (
            f"(SELECT {q_col} FROM {q_tbl} WHERE {q_col} IS NOT NULL LIMIT {safe_sample})"
            " AS _probe_src"
        )
    else:
        source = q_tbl
    return (
        f"SELECT DISTINCT {q_col} FROM {source} "
        f"WHERE {q_col} IS NOT NULL AND ({where_clause}) LIMIT {safe_limit}"
    )
