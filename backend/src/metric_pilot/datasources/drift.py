"""Live database schema drift inspector comparing physical columns against app.column_meta."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ColumnMetaModel,
    DataSourceModel,
    KnowledgeBaseModel,
    TableMetaModel,
)
from metric_pilot.security.crypto import build_secret_box


def _norm_type(raw_type: str) -> str:
    t = (raw_type or "").strip().lower()
    if t in {"character varying", "varchar", "char", "character", "text", "string"}:
        return "text"
    if t in {"integer", "int", "int4", "bigint", "int8", "smallint", "int2", "tinyint"}:
        return "int"
    if t in {"numeric", "decimal", "double precision", "double", "float", "real", "float4", "float8"}:
        return "number"
    if "timestamp" in t or t == "datetime":
        return "timestamp"
    if t == "date":
        return "date"
    if t in {"boolean", "bool"}:
        return "bool"
    return t


def compute_schema_drift(
    expected_columns: dict[str, dict[str, str]],
    live_columns: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Compare expected KB metadata {table: {col: type}} against live DB schema."""
    missing_tables: list[str] = []
    added_columns: list[dict[str, str]] = []
    removed_columns: list[dict[str, str]] = []
    type_changed_columns: list[dict[str, str]] = []

    for tbl_name, exp_cols in sorted(expected_columns.items()):
        live_cols = live_columns.get(tbl_name)
        if live_cols is None:
            missing_tables.append(tbl_name)
            continue
        for col_name, exp_type in sorted(exp_cols.items()):
            if col_name not in live_cols:
                removed_columns.append({"table": tbl_name, "column": col_name, "expected_type": exp_type})
            else:
                live_type = live_cols[col_name]
                if _norm_type(exp_type) != _norm_type(live_type):
                    type_changed_columns.append(
                        {
                            "table": tbl_name,
                            "column": col_name,
                            "expected_type": exp_type,
                            "live_type": live_type,
                        }
                    )
        for col_name, live_type in sorted(live_cols.items()):
            if col_name not in exp_cols:
                added_columns.append({"table": tbl_name, "column": col_name, "live_type": live_type})

    has_drift = bool(
        missing_tables or added_columns or removed_columns or type_changed_columns
    )
    return {
        "has_drift": has_drift,
        "checked_tables": len(expected_columns),
        "missing_tables": missing_tables,
        "added_columns": added_columns,
        "removed_columns": removed_columns,
        "type_changed_columns": type_changed_columns,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


async def _fetch_live_columns(
    conn: Any,
    *,
    dialect: str,
    schema_name: str,
    table_names: list[str],
) -> dict[str, dict[str, str]]:
    if not table_names:
        return {}
    if dialect in {"mysql", "starrocks", "doris"}:
        sql = text(
            "SELECT table_name, column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = :schema"
        )
    else:
        sql = text(
            "SELECT table_name, column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = :schema"
        )
    rows = (await conn.execute(sql, {"schema": schema_name})).all()
    target_set = {t.lower() for t in table_names}
    live: dict[str, dict[str, str]] = {}
    for tbl, col, dtype in rows:
        t_str = str(tbl)
        if t_str.lower() in target_set:
            live.setdefault(t_str.lower(), {})[str(col).lower()] = str(dtype)
    return live


async def inspect_kb_schema_drift(
    db_manager: DatabaseManager, settings: Settings, kb_id: str
) -> dict[str, Any]:
    """Inspect a knowledge base's underlying database tables and return drift report."""
    async with db_manager.session() as session:
        kb = await session.get(KnowledgeBaseModel, kb_id)
        if kb is None:
            raise LookupError("知识库不存在")
        ds = await session.get(DataSourceModel, kb.datasource_id)
        if ds is None:
            raise LookupError("关联数据源不存在")
        tables = (
            await session.execute(
                select(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()
        cols = (
            await session.execute(
                select(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()

    tbl_name_by_id = {t.id: t.name.lower() for t in tables}
    expected: dict[str, dict[str, str]] = {t.name.lower(): {} for t in tables}
    for col in cols:
        tname = tbl_name_by_id.get(col.table_id)
        if tname:
            expected.setdefault(tname, {})[col.name.lower()] = col.data_type or "text"

    table_list = [t.name for t in tables]
    if ds.kind != "local_dw" and ds.connection_uri_encrypted:
        uri = build_secret_box(settings.app_secret_key or settings.jwt_secret_key).decrypt(
            ds.connection_uri_encrypted
        )
        engine = create_async_engine(uri, pool_pre_ping=True)
        try:
            async with engine.connect() as conn:
                live = await _fetch_live_columns(
                    conn,
                    dialect=ds.dialect,
                    schema_name=ds.schema_name,
                    table_names=table_list,
                )
        finally:
            await engine.dispose()
    else:
        async with db_manager.engine.connect() as conn:
            live = await _fetch_live_columns(
                conn,
                dialect="postgres",
                schema_name=ds.schema_name,
                table_names=table_list,
            )

    report = compute_schema_drift(expected, live)
    report["knowledge_base_id"] = kb_id
    report["knowledge_base_name"] = kb.name
    return report
