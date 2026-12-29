"""DW staging table writer and atomic single-transaction knowledge base publisher & editor."""

import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import delete, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from metric_pilot.datasources.file_parser import ParsedSheet, slugify_identifier
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ColumnMetaModel,
    DataSourceModel,
    EnumValueIndexModel,
    IngestionDraftModel,
    IngestionJobModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    MetricMetaModel,
    TableMetaModel,
)
from metric_pilot.ingestion.enricher import DraftReviewPayload, MetricDraft
from metric_pilot.ingestion.metric_versions import record_metric_version
from metric_pilot.ingestion.profiler import ColumnProfile, TableProfile
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.security.sql_guard import validate_identifier

LOCAL_DATASOURCE_ID = "local_retail_dw"
_ALLOWED_PG_TYPES = frozenset(
    {"boolean", "bigint", "numeric(18,4)", "date", "timestamp", "text"}
)


def _coerce_pg_value(value: Any, pg_type: str) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None

    if pg_type == "boolean":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() == "true"

    if pg_type == "bigint":
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        return int(float(str(value).strip()))

    if pg_type == "numeric(18,4)":
        if isinstance(value, Decimal):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return Decimal(str(value))
        try:
            return Decimal(str(value).strip())
        except InvalidOperation:
            return None

    if pg_type == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value).strip()[:10])

    if pg_type == "timestamp":
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        return datetime.fromisoformat(str(value).strip().replace(" ", "T"))

    return str(value)


def normalize_pg_type(raw_type: str) -> str:
    """Normalize PostgreSQL information_schema data_type names to allowed MetricPilot types."""
    low = (raw_type or "").strip().lower()
    if low in _ALLOWED_PG_TYPES:
        return low
    if low in {"character varying", "varchar", "char", "character", "text"}:
        return "text"
    if low in {"bigint", "integer", "int", "int4", "int8", "smallint"}:
        return "bigint"
    if low.startswith("numeric") or low.startswith("decimal") or low in {
        "double precision",
        "real",
        "float4",
        "float8",
    }:
        return "numeric(18,4)"
    if low == "date":
        return "date"
    if "timestamp" in low:
        return "timestamp"
    if low in {"boolean", "bool"}:
        return "boolean"
    return low or "text"


async def _alter_dw_column_type(
    conn: Any, table_name: str, col_name: str, target_type: str
) -> None:
    """Safely ALTER a physical dw table column to target_type with explicit USING cast."""
    clean_type = (target_type or "").strip().lower()
    if clean_type not in _ALLOWED_PG_TYPES:
        raise ValueError(f"不支持的字段类型: {target_type}")

    safe_tbl = validate_identifier(table_name)
    safe_col = validate_identifier(col_name)

    using_map = {
        "text": f'"{safe_col}"::text',
        "bigint": f'NULLIF(TRIM("{safe_col}"::text), \'\')::numeric::bigint',
        "numeric(18,4)": f'NULLIF(TRIM("{safe_col}"::text), \'\')::numeric(18,4)',
        "date": f'NULLIF(TRIM("{safe_col}"::text), \'\')::date',
        "timestamp": f'NULLIF(TRIM("{safe_col}"::text), \'\')::timestamp',
        "boolean": f'NULLIF(TRIM("{safe_col}"::text), \'\')::boolean',
    }
    using_expr = using_map[clean_type]
    ddl = (
        f'ALTER TABLE dw."{safe_tbl}" '
        f'ALTER COLUMN "{safe_col}" TYPE {clean_type} USING {using_expr}'
    )
    try:
        await conn.execute(text(ddl))
    except SQLAlchemyError as exc:
        raise ValueError(
            f"字段 {safe_tbl}.{safe_col} 无法转换为 {clean_type}，请检查数据格式是否兼容: {exc}"
        ) from exc


async def _sync_managed_table_types_and_stats(
    db_manager: DatabaseManager,
    tables: list[TableProfile],
    *,
    allow_type_alter: bool = True,
    existing_types_by_col: dict[str, str] | None = None,
) -> None:
    """Apply requested column type changes on dw tables and refresh time bounds/enums."""
    if not tables:
        return

    async with db_manager.engine.begin() as conn:
        for tbl in tables:
            safe_tbl = validate_identifier(tbl.name)
            exists = (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'dw' AND table_name = :tbl"
                    ),
                    {"tbl": safe_tbl},
                )
            ).first()
            if exists is None:
                raise ValueError(
                    f"暂存数据表 {tbl.name} 已不存在（可能原知识库已被删除），请重新上传文件导入"
                )
            if allow_type_alter:
                rows = (
                    await conn.execute(
                        text(
                            "SELECT column_name, data_type "
                            "FROM information_schema.columns "
                            "WHERE table_schema = 'dw' AND table_name = :tbl"
                        ),
                        {"tbl": safe_tbl},
                    )
                ).all()
                actual_types = {str(r[0]): normalize_pg_type(str(r[1])) for r in rows}

                for col in tbl.columns:
                    col_id = f"{tbl.name}.{col.name}"
                    raw_requested = (col.data_type or "").strip()
                    if (
                        existing_types_by_col is not None
                        and col_id in existing_types_by_col
                        and raw_requested == existing_types_by_col[col_id]
                    ):
                        continue
                    target_type = raw_requested.lower()
                    if target_type not in _ALLOWED_PG_TYPES:
                        raise ValueError(
                            f"表 {tbl.name} 字段 {col.name} 的类型 {col.data_type!r} 不受支持"
                        )
                    col.data_type = target_type
                    current_type = actual_types.get(col.name)
                    if current_type is not None and current_type != target_type:
                        await _alter_dw_column_type(conn, safe_tbl, col.name, target_type)

            time_col = next((c for c in tbl.columns if c.role == "time"), None)
            if time_col is not None:
                safe_tcol = validate_identifier(time_col.name)
                tbl.time_column = time_col.name
                if time_col.data_type in {"date", "timestamp"}:
                    bounds = (
                        await conn.execute(
                            text(
                                f'SELECT MIN("{safe_tcol}")::date::text, MAX("{safe_tcol}")::date::text '
                                f'FROM dw."{safe_tbl}"'
                            )
                        )
                    ).first()
                    if bounds is not None:
                        tbl.min_date = str(bounds[0]) if bounds[0] is not None else None
                        tbl.max_date = str(bounds[1]) if bounds[1] is not None else None
            else:
                tbl.time_column = None
                tbl.min_date = None
                tbl.max_date = None

            for col in tbl.columns:
                if col.is_enum_indexed and not col.enum_values:
                    safe_col = validate_identifier(col.name)
                    distinct_rows = (
                        await conn.execute(
                            text(
                                f'SELECT DISTINCT "{safe_col}"::text '
                                f'FROM dw."{safe_tbl}" '
                                f'WHERE "{safe_col}" IS NOT NULL '
                                f"LIMIT 500"
                            )
                        )
                    ).all()
                    col.enum_values = [
                        str(r[0]).strip()
                        for r in distinct_rows
                        if r[0] is not None and str(r[0]).strip()
                    ]


def _build_unique_metric_ids(
    kb_id: str, metrics: list[MetricDraft], *, append_mode: bool
) -> list[str]:
    seen: set[str] = set()
    ids: list[str] = []
    suffix = f"_{uuid.uuid4().hex[:4]}" if append_mode else ""
    for idx_m, metric in enumerate(metrics):
        base = f"{kb_id}.{slugify_identifier(metric.name, prefix=f'm_{idx_m}')}{suffix}"
        candidate = base
        counter = 1
        while candidate in seen:
            candidate = f"{base}_{counter}"
            counter += 1
        seen.add(candidate)
        ids.append(candidate)
    return ids


def _build_vector_specs(
    kb_id: str,
    tables: list[TableProfile],
    metrics: list[MetricDraft],
    *,
    metric_ids: list[str],
) -> list[dict[str, Any]]:
    vector_specs: list[dict[str, Any]] = []
    for tbl in tables:
        vector_specs.append(
            {
                "id": f"table::{kb_id}.{tbl.name}",
                "entity_type": "table",
                "entity_id": f"{kb_id}.{tbl.name}",
                "table_name": tbl.name,
                "content": f"表 {tbl.name}: {tbl.description}",
            }
        )
        for col in tbl.columns:
            col_key = f"{tbl.name}.{col.name}"
            col_id = f"{kb_id}.{col_key}"
            alias_part = f" 别名: {' '.join(col.aliases)}" if col.aliases else ""
            vector_specs.append(
                {
                    "id": f"col::{kb_id}::{col_key}::desc",
                    "entity_type": "column",
                    "entity_id": col_id,
                    "table_name": tbl.name,
                    "content": f"{tbl.name}.{col.name} {col.description}{alias_part}",
                }
            )
            for idx, alias in enumerate(col.aliases):
                vector_specs.append(
                    {
                        "id": f"col::{kb_id}::{col_key}::alias::{idx}",
                        "entity_type": "column",
                        "entity_id": col_id,
                        "table_name": tbl.name,
                        "content": f"{alias} ({col.name})",
                    }
                )

    for metric, metric_id in zip(metrics, metric_ids, strict=True):
        alias_part = f" 别名: {' '.join(metric.aliases)}" if metric.aliases else ""
        vector_specs.append(
            {
                "id": f"metric::{metric_id}::desc",
                "entity_type": "metric",
                "entity_id": metric_id,
                "table_name": "",
                "content": f"指标 {metric.name}{alias_part}: {metric.description}",
            }
        )
        for idx_a, alias in enumerate(metric.aliases):
            vector_specs.append(
                {
                    "id": f"metric::{metric_id}::alias::{idx_a}",
                    "entity_type": "metric",
                    "entity_id": metric_id,
                    "table_name": "",
                    "content": alias,
                }
            )
    return vector_specs


async def stage_sheets_to_dw(
    db_manager: DatabaseManager,
    sheets: list[ParsedSheet],
    profiles: list[TableProfile],
) -> list[str]:
    """Create staging tables in dw schema and batch-insert parsed rows."""
    if len(sheets) != len(profiles):
        raise ValueError("sheets and profiles count mismatch")

    created_tables: list[str] = []
    async with db_manager.engine.begin() as conn:
        for sheet, profile in zip(sheets, profiles, strict=True):
            table_name = validate_identifier(profile.name)
            col_defs: list[str] = []
            col_names: list[str] = []
            col_types: list[str] = []
            for col in profile.columns:
                cname = validate_identifier(col.name)
                pg_type = col.data_type if col.data_type in _ALLOWED_PG_TYPES else "text"
                col_names.append(cname)
                col_types.append(pg_type)
                col_defs.append(f'"{cname}" {pg_type}')

            await conn.execute(text(f'DROP TABLE IF EXISTS dw."{table_name}" CASCADE'))
            await conn.execute(
                text(f'CREATE TABLE dw."{table_name}" ({", ".join(col_defs)})')
            )

            quoted_cols = ", ".join(f'"{c}"' for c in col_names)
            placeholders = ", ".join(f":c{i}" for i in range(len(col_names)))
            insert_sql = text(
                f'INSERT INTO dw."{table_name}" ({quoted_cols}) VALUES ({placeholders})'
            )

            batch: list[dict[str, Any]] = []
            for row in sheet.rows:
                record = {
                    f"c{i}": _coerce_pg_value(row[i], col_types[i])
                    for i in range(len(col_names))
                }
                batch.append(record)
                if len(batch) >= 500:
                    await conn.execute(insert_sql, batch)
                    batch.clear()
            if batch:
                await conn.execute(insert_sql, batch)

            created_tables.append(table_name)

    return created_tables


async def publish_draft_atomically(
    db_manager: DatabaseManager,
    embedding_provider: EmbeddingProvider,
    draft_id: str,
    review: DraftReviewPayload,
    *,
    owner_id: str | None = None,
    visibility: str = "private",
    is_admin: bool = False,
) -> dict[str, Any]:
    """Atomically publish or append reviewed tables, columns, metrics, vectors, and enums."""
    kb_name = review.knowledge_base_name.strip()
    if not kb_name:
        raise ValueError("知识库名称不能为空")
    if not review.tables:
        raise ValueError("草稿至少需要包含一张数据表")

    seen_table_names: set[str] = set()
    for tbl in review.tables:
        validate_identifier(tbl.name)
        if tbl.name in seen_table_names:
            raise ValueError(f"草稿中存在重复的数据表名: {tbl.name}")
        seen_table_names.add(tbl.name)
        for col in tbl.columns:
            validate_identifier(col.name)

    is_append = review.publish_mode == "append"

    async with db_manager.session() as session:
        draft = await session.get(IngestionDraftModel, draft_id)
        if draft is None:
            raise ValueError("审核草稿不存在")

        datasource_id = draft.datasource_id or LOCAL_DATASOURCE_ID
        target_kb_id = (
            (review.knowledge_base_id or "").strip()
            or (draft.knowledge_base_id or "").strip()
            or ("" if is_append else f"{slugify_identifier(kb_name, prefix='kb')}_{uuid.uuid4().hex[:6]}")
        )
        if not target_kb_id:
            raise ValueError("追加模式必须指定目标知识库")
        validate_identifier(target_kb_id)

        if is_append:
            target_kb = await session.get(KnowledgeBaseModel, target_kb_id)
            if target_kb is None:
                raise ValueError("目标知识库不存在")
            if owner_id is not None and not is_admin and target_kb.owner_id != owner_id:
                raise PermissionError("无权向他人的知识库追加数据")
            if target_kb.datasource_id != datasource_id:
                raise ValueError("目标知识库与当前数据源不一致，无法跨数据源追加")
            kb_name = target_kb.name
            existing_tables = set(
                (
                    await session.execute(
                        select(TableMetaModel.name).where(
                            TableMetaModel.knowledge_base_id == target_kb_id
                        )
                    )
                ).scalars().all()
            )
            collisions = [tbl.name for tbl in review.tables if tbl.name in existing_tables]
            if collisions:
                raise ValueError(f"数据表 {', '.join(collisions)} 已存在于目标知识库中")
        else:
            dup = (
                await session.execute(
                    select(KnowledgeBaseModel.id).where(
                        KnowledgeBaseModel.name == kb_name,
                        KnowledgeBaseModel.id != target_kb_id,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                raise ValueError("知识库名称已存在，请更换名称")

        ds = await session.get(DataSourceModel, datasource_id)
        if ds is None and datasource_id == LOCAL_DATASOURCE_ID:
            ds = DataSourceModel(
                id=LOCAL_DATASOURCE_ID,
                name="内置本地分析数仓",
                kind="local_dw",
                dialect="postgres",
                schema_name="dw",
                is_read_only=True,
            )
            session.add(ds)
            await session.flush()
        elif ds is None:
            raise ValueError(f"关联的数据源 {datasource_id!r} 不存在")
        source_kind = draft.source_kind

    if source_kind == "file_upload":
        for tbl in review.tables:
            tbl.managed_upload = True
        await _sync_managed_table_types_and_stats(
            db_manager, review.tables, allow_type_alter=True
        )

    metric_ids = _build_unique_metric_ids(target_kb_id, review.metrics, append_mode=is_append)
    vector_specs = _build_vector_specs(
        target_kb_id, review.tables, review.metrics, metric_ids=metric_ids
    )
    embeddings = (
        await embedding_provider.embed_documents([item["content"] for item in vector_specs])
        if vector_specs
        else []
    )

    async with db_manager.session() as session:
        async with session.begin():
            draft = await session.get(IngestionDraftModel, draft_id)
            if draft is None:
                raise ValueError("审核草稿不存在")

            kb = await session.get(KnowledgeBaseModel, target_kb_id)
            if kb is None:
                session.add(
                    KnowledgeBaseModel(
                        id=target_kb_id,
                        name=kb_name,
                        description=review.knowledge_base_description,
                        datasource_id=datasource_id,
                        owner_id=owner_id or draft.owner_id,
                        visibility=visibility if visibility in {"public", "private"} else "private",
                    )
                )
            elif not is_append:
                kb.name = kb_name
                kb.description = review.knowledge_base_description
            await session.flush()

            if not is_append:
                await session.execute(
                    delete(MetadataVectorModel).where(
                        MetadataVectorModel.knowledge_base_id == target_kb_id
                    )
                )
                await session.execute(
                    delete(EnumValueIndexModel).where(
                        EnumValueIndexModel.knowledge_base_id == target_kb_id
                    )
                )
                await session.execute(
                    delete(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == target_kb_id)
                )
                await session.execute(
                    delete(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == target_kb_id)
                )
                await session.execute(
                    delete(TableMetaModel).where(TableMetaModel.knowledge_base_id == target_kb_id)
                )
                await session.flush()

            managed_upload = draft.source_kind == "file_upload"
            for tbl in review.tables:
                table_id = f"{target_kb_id}.{tbl.name}"
                session.add(
                    TableMetaModel(
                        id=table_id,
                        knowledge_base_id=target_kb_id,
                        name=tbl.name,
                        role=tbl.role,
                        description=tbl.description,
                        row_count=tbl.row_count,
                        time_column=tbl.time_column,
                        min_date=tbl.min_date,
                        max_date=tbl.max_date,
                        profile_json={
                            "managed_upload": managed_upload,
                            "draft_id": draft_id,
                            "source_name": tbl.source_name,
                        },
                    )
                )
            await session.flush()

            enum_count = 0
            for tbl in review.tables:
                table_id = f"{target_kb_id}.{tbl.name}"
                for col in tbl.columns:
                    col_id = f"{target_kb_id}.{tbl.name}.{col.name}"
                    session.add(
                        ColumnMetaModel(
                            id=col_id,
                            knowledge_base_id=target_kb_id,
                            table_id=table_id,
                            name=col.name,
                            data_type=col.data_type,
                            role=col.role,
                            description=col.description,
                            aliases=col.aliases,
                            sample_values=col.sample_values[:8],
                            cardinality=col.cardinality,
                            null_ratio=col.null_ratio,
                            is_enum_indexed=col.is_enum_indexed,
                            references_column_id=col.references_column_id,
                        )
                    )
            await session.flush()

            for tbl in review.tables:
                for col in tbl.columns:
                    if not col.is_enum_indexed:
                        continue
                    col_id = f"{target_kb_id}.{tbl.name}.{col.name}"
                    vals = col.enum_values or [str(v) for v in col.sample_values]
                    seen_vals: set[str] = set()
                    for val in vals[:500]:
                        text_val = str(val).strip()
                        if not text_val or text_val in seen_vals:
                            continue
                        seen_vals.add(text_val)
                        session.add(
                            EnumValueIndexModel(
                                knowledge_base_id=target_kb_id,
                                table_name=tbl.name,
                                column_name=col.name,
                                column_id=col_id,
                                value_text=text_val[:256],
                            )
                        )
                        enum_count += 1

            for metric, metric_id in zip(review.metrics, metric_ids, strict=True):
                session.add(
                    MetricMetaModel(
                        id=metric_id,
                        knowledge_base_id=target_kb_id,
                        name=metric.name,
                        aliases=metric.aliases,
                        description=metric.description,
                        formula_sql=metric.formula_sql,
                        dependent_columns=metric.dependent_columns,
                        is_default=metric.is_default,
                    )
                )

            for spec, vec in zip(vector_specs, embeddings, strict=True):
                session.add(
                    MetadataVectorModel(
                        id=spec["id"],
                        knowledge_base_id=target_kb_id,
                        entity_type=spec["entity_type"],
                        entity_id=spec["entity_id"],
                        table_name=spec["table_name"],
                        content=spec["content"],
                        embedding=vec,
                        metadata_json={},
                    )
                )

            draft.status = "published"
            draft.knowledge_base_id = target_kb_id
            draft.knowledge_base_name = kb_name
            draft.draft_json = review.model_dump()
            await session.execute(
                update(IngestionJobModel)
                .where(IngestionJobModel.draft_id == draft_id)
                .values(
                    stage="已发布",
                    knowledge_base_id=target_kb_id,
                    knowledge_base_name=kb_name,
                    draft_id=None,
                )
            )

    return {
        "knowledge_base_id": target_kb_id,
        "knowledge_base_name": kb_name,
        "publish_mode": review.publish_mode,
        "tables": len(review.tables),
        "metrics": len(review.metrics),
        "vectors": len(vector_specs),
        "enum_values": enum_count,
    }


async def get_knowledge_base_editor_payload(
    db_manager: DatabaseManager, kb_id: str
) -> dict[str, Any] | None:
    """Load complete editable tables, columns, enums, joins, and metrics for a KB."""
    async with db_manager.session() as session:
        kb = await session.get(KnowledgeBaseModel, kb_id)
        if kb is None:
            return None

        table_rows = (
            await session.execute(
                select(TableMetaModel)
                .where(TableMetaModel.knowledge_base_id == kb_id)
                .order_by(TableMetaModel.name)
            )
        ).scalars().all()
        column_rows = (
            await session.execute(
                select(ColumnMetaModel)
                .where(ColumnMetaModel.knowledge_base_id == kb_id)
                .order_by(ColumnMetaModel.name)
            )
        ).scalars().all()
        metric_rows = (
            await session.execute(
                select(MetricMetaModel)
                .where(MetricMetaModel.knowledge_base_id == kb_id)
                .order_by(MetricMetaModel.name)
            )
        ).scalars().all()
        enum_rows = (
            await session.execute(
                select(EnumValueIndexModel)
                .where(EnumValueIndexModel.knowledge_base_id == kb_id)
                .order_by(EnumValueIndexModel.id)
            )
        ).scalars().all()

        enums_by_col: dict[str, list[str]] = {}
        for er in enum_rows:
            enums_by_col.setdefault(er.column_id, []).append(er.value_text)

        cols_by_table: dict[str, list[ColumnMetaModel]] = {}
        for cr in column_rows:
            cols_by_table.setdefault(cr.table_id, []).append(cr)

        suggested_joins: list[dict[str, str]] = []
        tables_out: list[dict[str, Any]] = []
        for tbl in table_rows:
            pjson = tbl.profile_json or {}
            managed = bool(pjson.get("managed_upload") is True)
            cols_out: list[dict[str, Any]] = []
            for col in cols_by_table.get(tbl.id, []):
                if col.references_column_id:
                    suggested_joins.append(
                        {
                            "from_column": f"{tbl.name}.{col.name}",
                            "to_column": col.references_column_id,
                            "reason": "已配置外键关联",
                        }
                    )
                cols_out.append(
                    ColumnProfile(
                        name=col.name,
                        original_name="",
                        data_type=col.data_type,
                        role=col.role,  # type: ignore[arg-type]
                        description=col.description,
                        aliases=list(col.aliases or []),
                        sample_values=list(col.sample_values or []),
                        cardinality=col.cardinality,
                        null_ratio=col.null_ratio,
                        is_enum_indexed=col.is_enum_indexed,
                        enum_values=enums_by_col.get(col.id, []),
                        references_column_id=col.references_column_id,
                    ).model_dump()
                )
            tables_out.append(
                {
                    "name": tbl.name,
                    "source_name": str(pjson.get("source_name", "")),
                    "role": tbl.role,
                    "description": tbl.description,
                    "row_count": tbl.row_count,
                    "time_column": tbl.time_column,
                    "min_date": tbl.min_date,
                    "max_date": tbl.max_date,
                    "managed_upload": managed,
                    "columns": cols_out,
                }
            )

        metrics_out = [
            MetricDraft(
                name=m.name,
                aliases=list(m.aliases or []),
                description=m.description,
                formula_sql=m.formula_sql,
                dependent_columns=list(m.dependent_columns or []),
                is_default=m.is_default,
            ).model_dump()
            for m in metric_rows
        ]

        return {
            "knowledge_base_id": kb.id,
            "knowledge_base_name": kb.name,
            "knowledge_base_description": kb.description,
            "datasource_id": kb.datasource_id,
            "datasource_kind": kb.datasource.kind,
            "dialect": kb.datasource.dialect,
            "tables": tables_out,
            "metrics": metrics_out,
            "suggested_joins": suggested_joins,
        }


async def update_knowledge_base_atomically(
    db_manager: DatabaseManager,
    embedding_provider: EmbeddingProvider,
    kb_id: str,
    review: DraftReviewPayload,
    *,
    actor_username: str = "system",
    change_note: str = "编辑知识库口径",
) -> dict[str, Any]:
    """Update a published KB's metadata, metrics, managed column types, vectors, and enums."""
    kb_name = review.knowledge_base_name.strip()
    if not kb_name:
        raise ValueError("知识库名称不能为空")
    if not review.tables:
        raise ValueError("知识库至少需要保留一张数据表")

    seen_table_names: set[str] = set()
    for tbl in review.tables:
        validate_identifier(tbl.name)
        if tbl.name in seen_table_names:
            raise ValueError(f"存在重复的数据表名: {tbl.name}")
        seen_table_names.add(tbl.name)
        for col in tbl.columns:
            validate_identifier(col.name)

    async with db_manager.session() as session:
        kb = await session.get(KnowledgeBaseModel, kb_id)
        if kb is None:
            raise KeyError("知识库不存在")

        dup = (
            await session.execute(
                select(KnowledgeBaseModel.id).where(
                    KnowledgeBaseModel.name == kb_name,
                    KnowledgeBaseModel.id != kb_id,
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ValueError("知识库名称已存在，请使用其他名称")

        existing_tbl_rows = (
            await session.execute(
                select(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()
        existing_col_rows = (
            await session.execute(
                select(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()
        existing_enum_rows = (
            await session.execute(
                select(EnumValueIndexModel).where(EnumValueIndexModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()

        datasource_kind = kb.datasource.kind

    existing_tables_by_id = {t.id: t for t in existing_tbl_rows}
    existing_tables_by_name = {t.name: t for t in existing_tbl_rows}
    existing_cols_by_key: dict[str, ColumnMetaModel] = {}
    for c in existing_col_rows:
        parent_tbl = existing_tables_by_id.get(c.table_id)
        col_key = f"{parent_tbl.name}.{c.name}" if parent_tbl is not None else c.id
        existing_cols_by_key[col_key] = c
    existing_enums_by_col: dict[str, list[str]] = {}
    for er in existing_enum_rows:
        existing_enums_by_col.setdefault(f"{er.table_name}.{er.column_name}", []).append(
            er.value_text
        )

    for tbl in review.tables:
        if tbl.name not in existing_tables_by_name:
            raise ValueError(f"数据表 {tbl.name} 不属于当前知识库，请通过上传或数据源追加导入")

    removed_table_names = set(existing_tables_by_name) - seen_table_names
    removed_managed_tables = [
        t.name
        for t in existing_tbl_rows
        if t.name in removed_table_names and (t.profile_json or {}).get("managed_upload") is True
    ]

    valid_col_ids = {f"{tbl.name}.{col.name}" for tbl in review.tables for col in tbl.columns}
    is_local_dw = datasource_kind == "local_dw"

    for tbl in review.tables:
        stored_tbl = existing_tables_by_name[tbl.name]
        is_managed = bool((stored_tbl.profile_json or {}).get("managed_upload") is True)
        tbl.managed_upload = is_managed
        if tbl.row_count <= 0 and stored_tbl.row_count > 0:
            tbl.row_count = stored_tbl.row_count

        for col in tbl.columns:
            col_key = f"{tbl.name}.{col.name}"
            stored_col = existing_cols_by_key.get(col_key)
            if stored_col is not None:
                if not is_local_dw and col.data_type != stored_col.data_type:
                    raise ValueError(
                        f"表 {tbl.name} 为外部只读数据源表，不支持修改字段 {col.name} 的物理类型"
                    )
                if not col.sample_values and stored_col.sample_values:
                    col.sample_values = list(stored_col.sample_values)
                if col.cardinality == 0 and stored_col.cardinality > 0:
                    col.cardinality = stored_col.cardinality
                    col.null_ratio = stored_col.null_ratio
            if col.is_enum_indexed and not col.enum_values and col_key in existing_enums_by_col:
                col.enum_values = list(existing_enums_by_col[col_key])
            if col.references_column_id and col.references_column_id not in valid_col_ids:
                ref_table = col.references_column_id.split(".", 1)[0]
                if ref_table in removed_table_names:
                    col.references_column_id = None

    if is_local_dw:
        await _sync_managed_table_types_and_stats(
            db_manager,
            review.tables,
            allow_type_alter=True,
            existing_types_by_col={
                col_key: c.data_type for col_key, c in existing_cols_by_key.items()
            },
        )

    metric_ids = _build_unique_metric_ids(kb_id, review.metrics, append_mode=False)
    vector_specs = _build_vector_specs(
        kb_id, review.tables, review.metrics, metric_ids=metric_ids
    )
    embeddings = (
        await embedding_provider.embed_documents([item["content"] for item in vector_specs])
        if vector_specs
        else []
    )

    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, kb_id)
            if kb is None:
                raise KeyError("知识库不存在")
            kb.name = kb_name
            kb.description = review.knowledge_base_description
            await session.flush()

            await session.execute(
                delete(MetadataVectorModel).where(MetadataVectorModel.knowledge_base_id == kb_id)
            )
            await session.execute(
                delete(EnumValueIndexModel).where(EnumValueIndexModel.knowledge_base_id == kb_id)
            )
            await session.execute(
                delete(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == kb_id)
            )
            await session.execute(
                delete(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id)
            )
            await session.execute(
                delete(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id)
            )
            await session.flush()

            for tbl in review.tables:
                stored_tbl = existing_tables_by_name[tbl.name]
                table_id = f"{kb_id}.{tbl.name}"
                session.add(
                    TableMetaModel(
                        id=table_id,
                        knowledge_base_id=kb_id,
                        name=tbl.name,
                        role=tbl.role,
                        description=tbl.description,
                        row_count=tbl.row_count,
                        time_column=tbl.time_column,
                        min_date=tbl.min_date,
                        max_date=tbl.max_date,
                        profile_json=dict(stored_tbl.profile_json or {}),
                    )
                )
            await session.flush()

            enum_count = 0
            for tbl in review.tables:
                table_id = f"{kb_id}.{tbl.name}"
                for col in tbl.columns:
                    col_id = f"{kb_id}.{tbl.name}.{col.name}"
                    session.add(
                        ColumnMetaModel(
                            id=col_id,
                            knowledge_base_id=kb_id,
                            table_id=table_id,
                            name=col.name,
                            data_type=col.data_type,
                            role=col.role,
                            description=col.description,
                            aliases=col.aliases,
                            sample_values=col.sample_values[:8],
                            cardinality=col.cardinality,
                            null_ratio=col.null_ratio,
                            is_enum_indexed=col.is_enum_indexed,
                            references_column_id=col.references_column_id,
                        )
                    )
            await session.flush()

            for tbl in review.tables:
                for col in tbl.columns:
                    if not col.is_enum_indexed:
                        continue
                    col_id = f"{kb_id}.{tbl.name}.{col.name}"
                    vals = col.enum_values or [str(v) for v in col.sample_values]
                    seen_vals: set[str] = set()
                    for val in vals[:500]:
                        text_val = str(val).strip()
                        if not text_val or text_val in seen_vals:
                            continue
                        seen_vals.add(text_val)
                        session.add(
                            EnumValueIndexModel(
                                knowledge_base_id=kb_id,
                                table_name=tbl.name,
                                column_name=col.name,
                                column_id=col_id,
                                value_text=text_val[:256],
                            )
                        )
                        enum_count += 1

            for metric, metric_id in zip(review.metrics, metric_ids, strict=True):
                deps = [d for d in metric.dependent_columns if d in valid_col_ids]
                session.add(
                    MetricMetaModel(
                        id=metric_id,
                        knowledge_base_id=kb_id,
                        name=metric.name,
                        aliases=metric.aliases,
                        description=metric.description,
                        formula_sql=metric.formula_sql,
                        dependent_columns=deps or metric.dependent_columns,
                        is_default=metric.is_default,
                    )
                )

            for spec, vec in zip(vector_specs, embeddings, strict=True):
                session.add(
                    MetadataVectorModel(
                        id=spec["id"],
                        knowledge_base_id=kb_id,
                        entity_type=spec["entity_type"],
                        entity_id=spec["entity_id"],
                        table_name=spec["table_name"],
                        content=spec["content"],
                        embedding=vec,
                        metadata_json={},
                    )
                )

            await record_metric_version(
                session,
                kb_id,
                actor_username=actor_username,
                change_note=change_note,
            )

    if removed_managed_tables:
        async with db_manager.engine.begin() as conn:
            for tbl_name in removed_managed_tables:
                safe_name = validate_identifier(tbl_name)
                await conn.execute(text(f'DROP TABLE IF EXISTS dw."{safe_name}" CASCADE'))

    return {
        "knowledge_base_id": kb_id,
        "knowledge_base_name": kb_name,
        "tables": len(review.tables),
        "metrics": len(review.metrics),
        "vectors": len(vector_specs),
        "enum_values": enum_count,
        "removed_tables": len(removed_managed_tables),
    }


async def discard_draft(db_manager: DatabaseManager, draft_id: str) -> bool:
    """Delete a draft, its linked upload jobs, and only its own staged tables in dw."""
    staging_tables: list[str] = []
    file_paths: list[str] = []
    async with db_manager.session() as session:
        async with session.begin():
            draft = await session.get(IngestionDraftModel, draft_id)
            if draft is None:
                return False
            staging_tables = list(draft.staging_tables_json or [])
            job_rows = (
                await session.execute(
                    select(IngestionJobModel).where(IngestionJobModel.draft_id == draft_id)
                )
            ).scalars().all()
            file_paths = [j.file_path for j in job_rows if j.file_path]
            await session.execute(
                delete(IngestionJobModel).where(IngestionJobModel.draft_id == draft_id)
            )
            await session.delete(draft)

    if staging_tables:
        async with db_manager.engine.begin() as conn:
            for tbl_name in staging_tables:
                safe_name = validate_identifier(str(tbl_name))
                await conn.execute(text(f'DROP TABLE IF EXISTS dw."{safe_name}" CASCADE'))

    for fp in file_paths:
        try:
            Path(fp).unlink(missing_ok=True)
        except OSError:
            pass

    return True


async def delete_knowledge_base(db_manager: DatabaseManager, kb_id: str) -> bool:
    """Delete a knowledge base, its linked drafts/jobs, and upload-managed physical dw tables."""
    managed_tables: list[str] = []
    file_paths: list[str] = []
    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, kb_id)
            if kb is None:
                return False
            tbl_rows = (
                await session.execute(
                    select(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id)
                )
            ).scalars().all()
            for tbl in tbl_rows:
                if (tbl.profile_json or {}).get("managed_upload") is True:
                    managed_tables.append(tbl.name)
            draft_ids = list(
                (
                    await session.execute(
                        select(IngestionDraftModel.id).where(
                            IngestionDraftModel.knowledge_base_id == kb_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            job_filter = (
                or_(
                    IngestionJobModel.knowledge_base_id == kb_id,
                    IngestionJobModel.draft_id.in_(draft_ids),
                )
                if draft_ids
                else (IngestionJobModel.knowledge_base_id == kb_id)
            )
            job_rows = (
                await session.execute(select(IngestionJobModel).where(job_filter))
            ).scalars().all()
            file_paths = [j.file_path for j in job_rows if j.file_path]
            await session.execute(delete(IngestionJobModel).where(job_filter))
            await session.execute(
                delete(IngestionDraftModel).where(
                    IngestionDraftModel.knowledge_base_id == kb_id
                )
            )
            await session.delete(kb)

    if managed_tables:
        async with db_manager.engine.begin() as conn:
            for tbl_name in managed_tables:
                safe_name = validate_identifier(tbl_name)
                await conn.execute(text(f'DROP TABLE IF EXISTS dw."{safe_name}" CASCADE'))

    for fp in file_paths:
        try:
            Path(fp).unlink(missing_ok=True)
        except OSError:
            pass

    return True
