"""Live database schema drift inspector comparing physical columns against app.column_meta."""

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import create_async_engine

from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ColumnMetaModel,
    DataSourceModel,
    KnowledgeBaseModel,
    SchemaDriftAlertModel,
    TableMetaModel,
)
from metric_pilot.security.crypto import build_secret_box

logger = get_logger(__name__)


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
        from sqlalchemy import text

        sql = text(
            "SELECT table_name, column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = :schema"
        )
    else:
        from sqlalchemy import text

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
        if ds.dialect == "clickhouse":
            from metric_pilot.datasources.olap_and_mssql import ClickHouseHttpExecutor

            live = await ClickHouseHttpExecutor(
                uri, schema_name=ds.schema_name
            ).fetch_live_columns(ds.schema_name, table_list)
        elif ds.dialect == "mssql":
            from metric_pilot.datasources.olap_and_mssql import MssqlTdsExecutor

            live = await MssqlTdsExecutor(
                uri, schema_name=ds.schema_name
            ).fetch_live_columns(ds.schema_name, table_list)
        else:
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


def build_drift_summary(drift_report: dict[str, Any]) -> tuple[str, str]:
    """Return (severity, human_readable_summary) for a schema drift report."""
    missing = list(drift_report.get("missing_tables") or [])
    removed = list(drift_report.get("removed_columns") or [])
    changed = list(drift_report.get("type_changed_columns") or [])
    added = list(drift_report.get("added_columns") or [])
    parts: list[str] = []
    if missing:
        parts.append(f"缺失表 {len(missing)} 张（{', '.join(missing[:3])}）")
    if removed:
        cols_preview = ", ".join(f"{c['table']}.{c['column']}" for c in removed[:3])
        parts.append(f"删减字段 {len(removed)} 个（{cols_preview}）")
    if changed:
        cols_preview = ", ".join(f"{c['table']}.{c['column']}" for c in changed[:3])
        parts.append(f"类型变更 {len(changed)} 个（{cols_preview}）")
    if added:
        parts.append(f"新增字段 {len(added)} 个")
    severity = "high" if (missing or removed or changed) else "medium"
    return severity, ("；".join(parts) if parts else "检测到表结构变更")


async def record_drift_alert_if_needed(
    db_manager: DatabaseManager,
    settings: Settings,
    kb_id: str,
    drift_report: dict[str, Any],
) -> dict[str, Any] | None:
    """Persist a deduplicated drift alert and optionally notify via webhook."""
    if not drift_report.get("has_drift"):
        return None
    severity, summary = build_drift_summary(drift_report)
    kb_name = str(drift_report.get("knowledge_base_name") or kb_id)
    created_new = False
    alert_dict: dict[str, Any] | None = None

    async with db_manager.session() as session:
        async with session.begin():
            latest = (
                await session.execute(
                    select(SchemaDriftAlertModel)
                    .where(
                        SchemaDriftAlertModel.knowledge_base_id == kb_id,
                        SchemaDriftAlertModel.is_acknowledged.is_(False),
                    )
                    .order_by(desc(SchemaDriftAlertModel.created_at))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest is not None and latest.summary == summary:
                latest.drift_json = dict(drift_report)
                alert_dict = {
                    "id": latest.id,
                    "knowledge_base_id": kb_id,
                    "knowledge_base_name": latest.knowledge_base_name or kb_name,
                    "severity": latest.severity,
                    "summary": latest.summary,
                    "deduped": True,
                }
            else:
                row = SchemaDriftAlertModel(
                    id=f"drf_{uuid.uuid4().hex[:12]}",
                    knowledge_base_id=kb_id,
                    knowledge_base_name=kb_name,
                    severity=severity,
                    summary=summary,
                    drift_json=dict(drift_report),
                    is_acknowledged=False,
                )
                session.add(row)
                created_new = True
                alert_dict = {
                    "id": row.id,
                    "knowledge_base_id": kb_id,
                    "knowledge_base_name": kb_name,
                    "severity": severity,
                    "summary": summary,
                    "deduped": False,
                }

    webhook_url = (getattr(settings, "schema_drift_webhook_url", "") or "").strip()
    if created_new and webhook_url:
        try:
            from metric_pilot.reports.scheduler import (
                _post_webhook,
                build_webhook_request,
                validate_webhook_url,
            )

            validate_webhook_url(webhook_url)
            channel = "webhook"
            low = webhook_url.lower()
            if "feishu.cn" in low or "larksuite.com" in low:
                channel = "feishu"
            elif "dingtalk.com" in low:
                channel = "dingtalk"
            elif "weixin.qq.com" in low:
                channel = "wecom"
            md = f"**知识库**：{kb_name}\n**风险级别**：{'高危' if severity == 'high' else '提示'}\n**变更摘要**：{summary}"
            target_url, payload, headers = build_webhook_request(
                channel, webhook_url, f"表结构漂移告警 · {kb_name}", md
            )
            await _post_webhook(
                channel,
                target_url,
                payload,
                headers,
                max_retries=getattr(settings, "webhook_max_retries", 3),
                retry_base_seconds=getattr(settings, "webhook_retry_base_seconds", 1.0),
            )
        except Exception as exc:
            logger.warning("schema_drift_webhook_failed", kb_id=kb_id, error=str(exc))

    return alert_dict


async def run_schema_drift_sweep(
    db_manager: DatabaseManager,
    settings: Settings,
) -> list[dict[str, Any]]:
    """Inspect all external-DB knowledge bases and emit alerts for any schema drift."""
    async with db_manager.session() as session:
        kb_rows = (
            await session.execute(
                select(KnowledgeBaseModel.id, DataSourceModel.kind)
                .join(DataSourceModel, KnowledgeBaseModel.datasource_id == DataSourceModel.id)
                .where(DataSourceModel.kind != "local_dw")
            )
        ).all()

    alerts: list[dict[str, Any]] = []
    for kb_id, _ in kb_rows:
        try:
            report = await inspect_kb_schema_drift(db_manager, settings, str(kb_id))
            emitted = await record_drift_alert_if_needed(db_manager, settings, str(kb_id), report)
            if emitted is not None:
                alerts.append(emitted)
        except Exception as exc:
            logger.warning("schema_drift_sweep_kb_failed", kb_id=kb_id, error=str(exc))
    return alerts


class SchemaDriftMonitor:
    """Periodic background task checking external data sources for schema drift."""

    def __init__(self, db_manager: DatabaseManager, settings: Settings) -> None:
        self._db_manager = db_manager
        self._settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        hours = int(getattr(self._settings, "schema_drift_check_hours", 24) or 0)
        if hours <= 0 or self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(max(1, hours) * 3600))

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop_event.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _loop(self, interval_seconds: int) -> None:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
            return
        except TimeoutError:
            pass
        while not self._stop_event.is_set():
            try:
                await run_schema_drift_sweep(self._db_manager, self._settings)
            except Exception as exc:
                logger.warning("schema_drift_monitor_tick_failed", error=str(exc))
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=float(interval_seconds))
                break
            except TimeoutError:
                continue
