"""Hybrid PostgreSQL metadata retriever combining pgvector HNSW and pg_trgm enum matching."""

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.config.logging import get_logger
from metric_pilot.db.models import (
    ColumnMetaModel,
    EnumValueIndexModel,
    GoldenSqlExampleModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    MetricMetaModel,
    TableMetaModel,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider

logger = get_logger(__name__)


@dataclass
class RetrievedColumn:
    """Hydrated column metadata for SQL generation prompts."""

    id: str
    table_id: str
    name: str
    data_type: str
    role: str
    description: str
    aliases: list[str] = field(default_factory=list)
    examples: list[Any] = field(default_factory=list)
    references_column_id: str | None = None


@dataclass
class RetrievedTable:
    """Hydrated table metadata along with relevant columns and profiling bounds."""

    id: str
    name: str
    role: str
    description: str
    row_count: int
    time_column: str | None
    min_date: str | None
    max_date: str | None
    columns: list[RetrievedColumn] = field(default_factory=list)


@dataclass
class RetrievedMetric:
    """Hydrated business metric metadata and SQL formula."""

    id: str
    name: str
    aliases: list[str]
    description: str
    formula_sql: str
    dependent_columns: list[str]


@dataclass(frozen=True)
class MatchedEnumValue:
    """Matched real enum value from enum_value_index."""

    column_id: str
    table_name: str
    column_name: str
    value_text: str


@dataclass(frozen=True)
class JoinEdge:
    """Foreign-key join relationship between two columns."""

    from_column: str
    to_column: str


@dataclass(frozen=True)
class RetrievedGoldenExample:
    """Validated Golden SQL Few-Shot example retrieved from feedback curation."""

    id: str
    question: str
    sql: str
    business_rule: str = ""


def _parse_fk_target_table(ref_col_id: str | None, kb_id: str) -> str | None:
    """Extract target table name from a foreign-key reference like 'dim.col' or 'kb.dim.col'."""
    if not ref_col_id or "." not in ref_col_id:
        return None
    cleaned = ref_col_id.strip()
    prefix = f"{kb_id}."
    if cleaned.startswith(prefix):
        cleaned = cleaned[len(prefix) :]
    parts = cleaned.split(".")
    if len(parts) >= 2 and parts[0].strip():
        return parts[0].strip()
    return None


@dataclass
class RetrievalBundle:
    """Complete schema, metric, join, and enum context assembled for SQL generation."""

    tables: list[RetrievedTable]
    metrics: list[RetrievedMetric]
    join_edges: list[JoinEdge]
    matched_values: list[MatchedEnumValue]
    degraded_notice: str = ""
    golden_examples: list[RetrievedGoldenExample] = field(default_factory=list)

    @property
    def table_names(self) -> list[str]:
        """Return ordered table names included in this retrieval bundle."""
        return [t.name for t in self.tables]

    @property
    def table_date_bounds(self) -> dict[str, dict[str, str | None]]:
        """Return date column and min/max date bounds keyed by table name."""
        return {
            t.name: {
                "time_column": t.time_column,
                "min_date": t.min_date,
                "max_date": t.max_date,
            }
            for t in self.tables
        }

    @property
    def probeable_text_columns(self) -> dict[str, dict[str, Any]]:
        """Return dimension text columns eligible for bounded zero-row live probing."""
        result: dict[str, dict[str, Any]] = {}
        text_types = ("char", "text", "string", "enum")
        for tbl in self.tables:
            for col in tbl.columns:
                if col.role != "dimension":
                    continue
                dtype = (col.data_type or "").lower()
                if not any(tok in dtype for tok in text_types):
                    continue
                result[f"{tbl.name.lower()}.{col.name.lower()}"] = {
                    "table": tbl.name,
                    "column": col.name,
                    "row_count": tbl.row_count,
                }
        return result

    def to_prompt_context(self) -> str:
        """Render a concise structured text block suitable for LLM prompts."""
        lines: list[str] = []
        if self.tables:
            lines.append("### 候选数据表与字段")
            for table in self.tables:
                time_bounds = ""
                if table.time_column and table.min_date and table.max_date:
                    time_bounds = (
                        f" | 时间字段: {table.time_column} ({table.min_date} ~ {table.max_date})"
                    )
                lines.append(
                    f"- 表 `{table.name}` [{table.role}] (约 {table.row_count} 行{time_bounds}): {table.description}"
                )
                for col in table.columns:
                    alias_text = f" | 别名: {', '.join(col.aliases)}" if col.aliases else ""
                    sample_text = (
                        f" | 示例值: {', '.join(str(v) for v in col.examples[:8])}"
                        if col.examples
                        else ""
                    )
                    fk_text = (
                        f" | 外键 -> {col.references_column_id}"
                        if col.references_column_id
                        else ""
                    )
                    lines.append(
                        f"  - `{col.name}` ({col.data_type}, {col.role}): {col.description}{alias_text}{sample_text}{fk_text}"
                    )

        if self.join_edges:
            lines.append("\n### 推荐关联关系 (JOIN)")
            for edge in self.join_edges:
                lines.append(f"- `{edge.from_column}` = `{edge.to_column}`")

        if self.metrics:
            lines.append("\n### 业务指标口径")
            for metric in self.metrics:
                alias_text = f" (别名: {', '.join(metric.aliases)})" if metric.aliases else ""
                deps = ", ".join(metric.dependent_columns)
                lines.append(
                    f"- **{metric.name}**{alias_text}: {metric.description} | 公式: `{metric.formula_sql}` | 依赖字段: [{deps}]"
                )

        if self.matched_values:
            lines.append("\n### 匹配到的真实枚举值")
            for val in self.matched_values:
                lines.append(
                    f"- `{val.table_name}.{val.column_name}` = '{val.value_text}'"
                )

        if self.golden_examples:
            lines.append("\n### 已验证的黄金 SQL 参考案例（优先复用同类口径与关联写法）")
            for idx, ex in enumerate(self.golden_examples, 1):
                rule_line = f"\n  口径说明: {ex.business_rule}" if ex.business_rule else ""
                lines.append(f"- 案例 {idx} 问题: {ex.question}{rule_line}\n  ```sql\n  {ex.sql}\n  ```")

        return "\n".join(lines)


class HybridRetriever(Protocol):
    """Protocol for metadata + enum retrieval."""

    async def retrieve(
        self,
        *,
        kb_id: str,
        column_queries: list[str],
        metric_queries: list[str],
        value_terms: list[str],
        top_k_columns: int = 18,
        top_k_metrics: int = 8,
        top_k_values: int = 12,
    ) -> RetrievalBundle:
        """Retrieve relevant tables, columns, metrics, join edges, and enum values."""
        ...


class PgHybridRetriever:
    """Single-transaction batched retriever over pgvector and pg_trgm in PostgreSQL."""

    def __init__(self, session: AsyncSession, embedding_provider: EmbeddingProvider) -> None:
        self.session = session
        self.embedding_provider = embedding_provider

    async def retrieve(
        self,
        *,
        kb_id: str,
        column_queries: list[str],
        metric_queries: list[str],
        value_terms: list[str],
        top_k_columns: int = 18,
        top_k_metrics: int = 8,
        top_k_values: int = 12,
        enum_similarity_threshold: float = 0.25,
        expand_fk_tables: bool = True,
        expand_all_tables: bool = False,
        user_query: str = "",
        top_k_examples: int = 3,
    ) -> RetrievalBundle:
        clean_col_queries = [q.strip() for q in column_queries if q and q.strip()]
        clean_metric_queries = [q.strip() for q in metric_queries if q and q.strip()]
        clean_value_terms = [t.strip() for t in value_terms if t and t.strip()]

        full_kb_table_rows: list[TableMetaModel] = []
        full_kb_mode = False
        if expand_all_tables:
            full_kb_table_rows = list(
                (
                    await self.session.execute(
                        select(TableMetaModel)
                        .where(TableMetaModel.knowledge_base_id == kb_id)
                        .order_by(TableMetaModel.name)
                    )
                )
                .scalars()
                .all()
            )
            if 0 < len(full_kb_table_rows) <= 20:
                full_kb_mode = True
            else:
                top_k_columns = max(top_k_columns, 36)
                top_k_metrics = max(top_k_metrics, 16)
                top_k_values = max(top_k_values, 24)

        candidate_col_ids: dict[str, float] = {}
        candidate_table_ids: set[str] = set()
        candidate_metric_ids: dict[str, float] = {}
        vec_by_text: dict[str, list[float]] = {}
        embedding_degraded = False
        degraded_notice = ""

        if not full_kb_mode:
            unique_texts = list(dict.fromkeys([*clean_col_queries, *clean_metric_queries]))
            if unique_texts:
                try:
                    embeddings = await self.embedding_provider.embed_documents(unique_texts)
                    vec_by_text = dict(zip(unique_texts, embeddings, strict=True))

                    # 1. Vector similarity search for columns & tables
                    for q in clean_col_queries:
                        vec = vec_by_text[q]
                        dist_col = MetadataVectorModel.embedding.cosine_distance(vec).label(
                            "distance"
                        )
                        rows = (
                            await self.session.execute(
                                select(
                                    MetadataVectorModel.entity_type,
                                    MetadataVectorModel.entity_id,
                                    dist_col,
                                )
                                .where(
                                    MetadataVectorModel.knowledge_base_id == kb_id,
                                    MetadataVectorModel.entity_type.in_(["column", "table"]),
                                )
                                .order_by(dist_col)
                                .limit(top_k_columns)
                            )
                        ).all()
                        for entity_type, entity_id, dist in rows:
                            score = float(dist)
                            if entity_type == "column":
                                if (
                                    entity_id not in candidate_col_ids
                                    or score < candidate_col_ids[entity_id]
                                ):
                                    candidate_col_ids[entity_id] = score
                            elif entity_type == "table":
                                candidate_table_ids.add(entity_id)

                    # 2. Vector similarity search for metrics
                    for q in clean_metric_queries:
                        vec = vec_by_text[q]
                        dist_col = MetadataVectorModel.embedding.cosine_distance(vec).label(
                            "distance"
                        )
                        rows = (
                            await self.session.execute(
                                select(MetadataVectorModel.entity_id, dist_col)
                                .where(
                                    MetadataVectorModel.knowledge_base_id == kb_id,
                                    MetadataVectorModel.entity_type == "metric",
                                )
                                .order_by(dist_col)
                                .limit(top_k_metrics)
                            )
                        ).all()
                        for entity_id, dist in rows:
                            score = float(dist)
                            if (
                                entity_id not in candidate_metric_ids
                                or score < candidate_metric_ids[entity_id]
                            ):
                                candidate_metric_ids[entity_id] = score
                except Exception as exc:
                    logger.warning(
                        "embedding_retrieve_degraded_to_keyword",
                        kb_id=kb_id,
                        error=str(exc),
                    )
                    embedding_degraded = True
                    degraded_notice = (
                        "向量检索服务（Embedding）当前不可用或超时，已自动降级为关键词与枚举匹配检索，"
                        "召回范围可能略有偏差。"
                    )

            # Keyword ILIKE fallback during expanded retrieval or Embedding outage
            if (expand_all_tables or embedding_degraded) and (
                clean_col_queries or clean_metric_queries
            ):
                kw_terms = list(dict.fromkeys([*clean_col_queries, *clean_metric_queries]))[:8]
                kw_table_conds = []
                kw_col_conds = []
                kw_metric_conds = []
                for term in kw_terms:
                    like_pat = f"%{term}%"
                    kw_table_conds.append(TableMetaModel.name.ilike(like_pat))
                    kw_table_conds.append(TableMetaModel.description.ilike(like_pat))
                    kw_col_conds.append(ColumnMetaModel.name.ilike(like_pat))
                    kw_col_conds.append(ColumnMetaModel.description.ilike(like_pat))
                    kw_metric_conds.append(MetricMetaModel.name.ilike(like_pat))
                    kw_metric_conds.append(MetricMetaModel.description.ilike(like_pat))
                    kw_metric_conds.append(MetricMetaModel.formula_sql.ilike(like_pat))
                matched_tbl_ids = (
                    await self.session.execute(
                        select(TableMetaModel.id).where(
                            TableMetaModel.knowledge_base_id == kb_id,
                            or_(*kw_table_conds),
                        )
                    )
                ).scalars().all()
                candidate_table_ids.update(matched_tbl_ids)
                matched_col_ids = (
                    await self.session.execute(
                        select(ColumnMetaModel.id)
                        .where(
                            ColumnMetaModel.knowledge_base_id == kb_id,
                            or_(*kw_col_conds),
                        )
                        .limit(top_k_columns)
                    )
                ).scalars().all()
                for cid in matched_col_ids:
                    candidate_col_ids.setdefault(cid, 0.2)
                if embedding_degraded:
                    matched_metric_ids = (
                        await self.session.execute(
                            select(MetricMetaModel.id)
                            .where(
                                MetricMetaModel.knowledge_base_id == kb_id,
                                or_(*kw_metric_conds),
                            )
                            .limit(top_k_metrics)
                        )
                    ).scalars().all()
                    for mid in matched_metric_ids:
                        candidate_metric_ids.setdefault(mid, 0.2)

            if embedding_degraded and not candidate_table_ids and not candidate_col_ids:
                all_tbls = list(
                    (
                        await self.session.execute(
                            select(TableMetaModel)
                            .where(TableMetaModel.knowledge_base_id == kb_id)
                            .order_by(TableMetaModel.name)
                        )
                    )
                    .scalars()
                    .all()
                )
                if 0 < len(all_tbls) <= 30:
                    full_kb_table_rows = all_tbls
                    full_kb_mode = True

        # 3. Trigram / ILIKE enum value search
        matched_values: list[MatchedEnumValue] = []
        if clean_value_terms:
            conditions = []
            similarity_exprs = []
            for term in clean_value_terms[:8]:
                conditions.append(EnumValueIndexModel.value_text.ilike(f"%{term}%"))
                conditions.append(
                    func.similarity(EnumValueIndexModel.value_text, term)
                    >= enum_similarity_threshold
                )
                similarity_exprs.append(func.similarity(EnumValueIndexModel.value_text, term))

            best_sim = (
                func.greatest(*similarity_exprs)
                if len(similarity_exprs) > 1
                else similarity_exprs[0]
            )
            enum_rows = (
                await self.session.execute(
                    select(EnumValueIndexModel)
                    .where(
                        EnumValueIndexModel.knowledge_base_id == kb_id,
                        or_(*conditions),
                    )
                    .order_by(best_sim.desc())
                    .limit(top_k_values)
                )
            ).scalars().all()
            seen_enum_pairs: set[tuple[str, str]] = set()
            for row in enum_rows:
                pair = (row.column_id, row.value_text)
                if pair in seen_enum_pairs:
                    continue
                seen_enum_pairs.add(pair)
                matched_values.append(
                    MatchedEnumValue(
                        column_id=row.column_id,
                        table_name=row.table_name,
                        column_name=row.column_name,
                        value_text=row.value_text,
                    )
                )
                candidate_col_ids.setdefault(row.column_id, 0.0)

        # 4. Batched hydration of metrics (zero N+1)
        metrics: list[RetrievedMetric] = []
        if full_kb_mode:
            metric_rows = (
                await self.session.execute(
                    select(MetricMetaModel)
                    .where(MetricMetaModel.knowledge_base_id == kb_id)
                    .order_by(MetricMetaModel.name)
                )
            ).scalars().all()
            for m in metric_rows:
                metrics.append(
                    RetrievedMetric(
                        id=m.id,
                        name=m.name,
                        aliases=list(m.aliases or []),
                        description=m.description,
                        formula_sql=m.formula_sql,
                        dependent_columns=list(m.dependent_columns or []),
                    )
                )
        elif candidate_metric_ids:
            ordered_metric_ids = sorted(
                candidate_metric_ids, key=lambda mid: candidate_metric_ids[mid]
            )[:top_k_metrics]
            metric_rows = (
                await self.session.execute(
                    select(MetricMetaModel).where(
                        MetricMetaModel.knowledge_base_id == kb_id,
                        MetricMetaModel.id.in_(ordered_metric_ids),
                    )
                )
            ).scalars().all()
            metric_by_id = {m.id: m for m in metric_rows}
            for mid in ordered_metric_ids:
                m = metric_by_id.get(mid)
                if m is None:
                    continue
                metrics.append(
                    RetrievedMetric(
                        id=m.id,
                        name=m.name,
                        aliases=list(m.aliases or []),
                        description=m.description,
                        formula_sql=m.formula_sql,
                        dependent_columns=list(m.dependent_columns or []),
                    )
                )
                for dep_col in m.dependent_columns or []:
                    scoped_dep = (
                        dep_col if dep_col.startswith(f"{kb_id}.") else f"{kb_id}.{dep_col}"
                    )
                    candidate_col_ids.setdefault(scoped_dep, 0.05)
                    candidate_col_ids.setdefault(dep_col, 0.05)

        # 5. Batched hydration of columns
        columns_by_id: dict[str, ColumnMetaModel] = {}
        if full_kb_mode:
            candidate_table_ids = {t.id for t in full_kb_table_rows}
            all_col_rows = (
                await self.session.execute(
                    select(ColumnMetaModel).where(
                        ColumnMetaModel.knowledge_base_id == kb_id,
                    )
                )
            ).scalars().all()
            for col in all_col_rows:
                columns_by_id[col.id] = col
            table_rows = full_kb_table_rows
        else:
            ordered_col_ids = sorted(
                candidate_col_ids, key=lambda cid: candidate_col_ids[cid]
            )[: top_k_columns + 16]
            if ordered_col_ids:
                col_rows = (
                    await self.session.execute(
                        select(ColumnMetaModel).where(
                            ColumnMetaModel.knowledge_base_id == kb_id,
                            ColumnMetaModel.id.in_(ordered_col_ids),
                        )
                    )
                ).scalars().all()
                for col in col_rows:
                    columns_by_id[col.id] = col
                    candidate_table_ids.add(col.table_id)

            if not candidate_table_ids:
                return RetrievalBundle(
                    tables=[],
                    metrics=metrics,
                    join_edges=[],
                    matched_values=matched_values,
                    degraded_notice=degraded_notice,
                )

            # 6. Expand PK/FK columns and optionally 1-hop FK target tables
            key_cols = (
                await self.session.execute(
                    select(ColumnMetaModel).where(
                        ColumnMetaModel.knowledge_base_id == kb_id,
                        ColumnMetaModel.table_id.in_(list(candidate_table_ids)),
                        ColumnMetaModel.role.in_(["pk", "fk"]),
                    )
                )
            ).scalars().all()
            for col in key_cols:
                columns_by_id.setdefault(col.id, col)

            if expand_fk_tables:
                fk_target_tables = {
                    tbl_name
                    for col in columns_by_id.values()
                    if (tbl_name := _parse_fk_target_table(col.references_column_id, kb_id))
                    is not None
                }
                if fk_target_tables:
                    fk_table_rows = (
                        await self.session.execute(
                            select(TableMetaModel).where(
                                TableMetaModel.knowledge_base_id == kb_id,
                                TableMetaModel.name.in_(list(fk_target_tables)),
                            )
                        )
                    ).scalars().all()
                    new_fk_table_ids = [
                        t.id for t in fk_table_rows if t.id not in candidate_table_ids
                    ]
                    if new_fk_table_ids:
                        candidate_table_ids.update(new_fk_table_ids)
                        fk_target_cols = (
                            await self.session.execute(
                                select(ColumnMetaModel).where(
                                    ColumnMetaModel.knowledge_base_id == kb_id,
                                    ColumnMetaModel.table_id.in_(new_fk_table_ids),
                                )
                            )
                        ).scalars().all()
                        role_priority = {
                            "pk": 0,
                            "fk": 1,
                            "time": 2,
                            "dimension": 3,
                            "measure": 4,
                        }
                        cols_per_new_tbl: dict[str, list[ColumnMetaModel]] = {}
                        for col in fk_target_cols:
                            cols_per_new_tbl.setdefault(col.table_id, []).append(col)
                        for tcols in cols_per_new_tbl.values():
                            tcols.sort(
                                key=lambda c: (role_priority.get(c.role, 5), c.name)
                            )
                            for col in tcols[:12]:
                                columns_by_id.setdefault(col.id, col)

            # Fetch all hydrated tables in one batched IN query
            table_rows = list(
                (
                    await self.session.execute(
                        select(TableMetaModel)
                        .where(
                            TableMetaModel.knowledge_base_id == kb_id,
                            TableMetaModel.id.in_(list(candidate_table_ids)),
                        )
                        .order_by(TableMetaModel.name)
                    )
                )
                .scalars()
                .all()
            )

        table_name_by_id = {t.id: t.name for t in table_rows}

        # Merge matched enum values into column examples
        matched_by_col: dict[str, list[str]] = {}
        for mv in matched_values:
            matched_by_col.setdefault(mv.column_id, []).append(mv.value_text)

        cols_by_table: dict[str, list[RetrievedColumn]] = {}
        join_edges: list[JoinEdge] = []
        seen_edges: set[tuple[str, str]] = set()

        for col in columns_by_id.values():
            examples = list(col.sample_values or [])
            for extra in matched_by_col.get(col.id, []):
                if extra not in examples:
                    examples.insert(0, extra)

            if col.references_column_id:
                from_ref = (
                    f"{table_name_by_id[col.table_id]}.{col.name}"
                    if col.table_id in table_name_by_id
                    else col.id
                )
                edge_key = (from_ref, col.references_column_id)
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    join_edges.append(
                        JoinEdge(from_column=from_ref, to_column=col.references_column_id)
                    )

            cols_by_table.setdefault(col.table_id, []).append(
                RetrievedColumn(
                    id=col.id,
                    table_id=col.table_id,
                    name=col.name,
                    data_type=col.data_type,
                    role=col.role,
                    description=col.description,
                    aliases=list(col.aliases or []),
                    examples=examples[:10],
                    references_column_id=col.references_column_id,
                )
            )

        tables: list[RetrievedTable] = []
        for table in table_rows:
            table_cols = sorted(
                cols_by_table.get(table.id, []),
                key=lambda c: (0 if c.role in ("pk", "fk") else 1, c.name),
            )
            tables.append(
                RetrievedTable(
                    id=table.id,
                    name=table.name,
                    role=table.role,
                    description=table.description,
                    row_count=table.row_count,
                    time_column=table.time_column,
                    min_date=table.min_date,
                    max_date=table.max_date,
                    columns=table_cols,
                )
            )

        golden_examples = await self._retrieve_golden_examples(
            kb_id=kb_id,
            user_query=(user_query or (clean_col_queries[0] if clean_col_queries else "")).strip(),
            query_vec=vec_by_text.get(clean_col_queries[0]) if clean_col_queries else None,
            embedding_degraded=embedding_degraded,
            top_k=top_k_examples,
        )

        return RetrievalBundle(
            tables=tables,
            metrics=metrics,
            join_edges=join_edges,
            matched_values=matched_values,
            degraded_notice=degraded_notice,
            golden_examples=golden_examples,
        )

    async def _retrieve_golden_examples(
        self,
        *,
        kb_id: str,
        user_query: str,
        query_vec: list[float] | None,
        embedding_degraded: bool,
        top_k: int = 3,
    ) -> list[RetrievedGoldenExample]:
        """Retrieve active Golden SQL Few-Shot examples via vector cosine or keyword fallback."""
        if top_k <= 0 or not user_query:
            return []

        ordered_ids: list[str] = []
        if query_vec is None and not embedding_degraded:
            try:
                vecs = await self.embedding_provider.embed_documents([user_query])
                if vecs and vecs[0]:
                    query_vec = vecs[0]
            except Exception:
                query_vec = None

        if query_vec is not None and not embedding_degraded:
            try:
                dist_col = MetadataVectorModel.embedding.cosine_distance(query_vec).label("distance")
                rows = (
                    await self.session.execute(
                        select(MetadataVectorModel.entity_id, dist_col)
                        .where(
                            MetadataVectorModel.knowledge_base_id == kb_id,
                            MetadataVectorModel.entity_type == "few_shot",
                            dist_col < 0.45,
                        )
                        .order_by(dist_col)
                        .limit(top_k)
                    )
                ).all()
                ordered_ids = [str(eid) for eid, _ in rows]
            except Exception as exc:
                logger.warning("golden_sql_vector_retrieve_failed", kb_id=kb_id, error=str(exc))

        selected_rows: list[GoldenSqlExampleModel] = []
        if ordered_ids:
            fetched = (
                await self.session.execute(
                    select(GoldenSqlExampleModel).where(
                        GoldenSqlExampleModel.knowledge_base_id == kb_id,
                        GoldenSqlExampleModel.is_active.is_(True),
                        GoldenSqlExampleModel.id.in_(ordered_ids),
                    )
                )
            ).scalars().all()
            by_id = {r.id: r for r in fetched}
            selected_rows = [by_id[eid] for eid in ordered_ids if eid in by_id]

        if not selected_rows:
            tokens = [
                tok
                for tok in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_]{2,}", user_query)
                if tok
            ][:6]
            if tokens:
                try:
                    conds = []
                    for tok in tokens:
                        pat = f"%{tok}%"
                        conds.append(GoldenSqlExampleModel.question.ilike(pat))
                        conds.append(GoldenSqlExampleModel.business_rule.ilike(pat))
                    selected_rows = list(
                        (
                            await self.session.execute(
                                select(GoldenSqlExampleModel)
                                .where(
                                    GoldenSqlExampleModel.knowledge_base_id == kb_id,
                                    GoldenSqlExampleModel.is_active.is_(True),
                                    or_(*conds),
                                )
                                .order_by(GoldenSqlExampleModel.hit_count.desc())
                                .limit(top_k)
                            )
                        )
                        .scalars()
                        .all()
                    )
                except Exception as exc:
                    logger.warning("golden_sql_keyword_retrieve_failed", kb_id=kb_id, error=str(exc))

        if selected_rows:
            hit_ids = [r.id for r in selected_rows]
            try:
                await self.session.execute(
                    update(GoldenSqlExampleModel)
                    .where(GoldenSqlExampleModel.id.in_(hit_ids))
                    .values(hit_count=GoldenSqlExampleModel.hit_count + 1)
                )
                await self.session.commit()
            except Exception:
                # Best-effort hit tracking must never fail query retrieval
                pass

        return [
            RetrievedGoldenExample(
                id=r.id,
                question=r.question,
                sql=r.sql,
                business_rule=r.business_rule or "",
            )
            for r in selected_rows
        ]

    async def retrieve_expanded(
        self,
        *,
        kb_id: str,
        query: str,
        column_queries: list[str],
        metric_queries: list[str],
        value_terms: list[str],
        missing_concepts: list[str],
    ) -> RetrievalBundle:
        """Broaden retrieval with missing concepts, relaxed enum thresholds, and full-KB fallback."""
        extra = [c.strip() for c in missing_concepts if c and c.strip()]
        merged_cols = list(dict.fromkeys([*column_queries, *extra, query.strip()]))
        merged_metrics = list(dict.fromkeys([*metric_queries, *extra]))
        merged_vals = list(dict.fromkeys([*value_terms, *extra]))
        return await self.retrieve(
            kb_id=kb_id,
            column_queries=merged_cols,
            metric_queries=merged_metrics,
            value_terms=merged_vals,
            top_k_columns=36,
            top_k_metrics=16,
            top_k_values=24,
            enum_similarity_threshold=0.15,
            expand_fk_tables=True,
            expand_all_tables=True,
        )

    async def find_alternative_kbs(
        self,
        *,
        exclude_kb_id: str,
        query: str,
        missing_concepts: list[str],
        limit: int = 3,
        user_id: str | None = None,
        is_admin: bool = False,
    ) -> list[dict[str, Any]]:
        """Probe other accessible knowledge bases for tables/columns/metrics matching missing concepts."""
        stmt = select(KnowledgeBaseModel).where(KnowledgeBaseModel.id != exclude_kb_id)
        if not is_admin:
            if user_id:
                stmt = stmt.where(
                    or_(
                        KnowledgeBaseModel.visibility == "public",
                        KnowledgeBaseModel.owner_id == user_id,
                    )
                )
            else:
                stmt = stmt.where(KnowledgeBaseModel.visibility == "public")
        other_kbs = (await self.session.execute(stmt)).scalars().all()
        if not other_kbs:
            return []

        kb_by_id = {kb.id: kb for kb in other_kbs}
        terms = list(
            dict.fromkeys(
                t.strip() for t in (*missing_concepts, query) if t and t.strip()
            )
        )[:6]
        if not terms:
            return []

        scores: dict[str, dict[str, Any]] = {}

        def _ensure_slot(kb_id: str) -> dict[str, Any]:
            return scores.setdefault(
                kb_id,
                {
                    "keyword_hits": 0,
                    "vector_hits": 0,
                    "best_distance": 1.0,
                    "matched_tables": [],
                    "matched_items": [],
                },
            )

        # 1. Lightweight keyword ILIKE matching across other KBs
        tbl_conds = []
        col_conds = []
        met_conds = []
        for term in terms:
            pat = f"%{term}%"
            tbl_conds.append(TableMetaModel.name.ilike(pat))
            tbl_conds.append(TableMetaModel.description.ilike(pat))
            col_conds.append(ColumnMetaModel.name.ilike(pat))
            col_conds.append(ColumnMetaModel.description.ilike(pat))
            met_conds.append(MetricMetaModel.name.ilike(pat))
            met_conds.append(MetricMetaModel.description.ilike(pat))

        tbl_hits = (
            await self.session.execute(
                select(TableMetaModel).where(
                    TableMetaModel.knowledge_base_id.in_(list(kb_by_id.keys())),
                    or_(*tbl_conds),
                )
            )
        ).scalars().all()
        for t in tbl_hits:
            slot = _ensure_slot(t.knowledge_base_id)
            slot["keyword_hits"] += 2
            if t.name not in slot["matched_tables"]:
                slot["matched_tables"].append(t.name)
            if t.name not in slot["matched_items"]:
                slot["matched_items"].append(t.name)

        col_hits = (
            await self.session.execute(
                select(ColumnMetaModel).where(
                    ColumnMetaModel.knowledge_base_id.in_(list(kb_by_id.keys())),
                    or_(*col_conds),
                )
            )
        ).scalars().all()
        for c in col_hits:
            slot = _ensure_slot(c.knowledge_base_id)
            slot["keyword_hits"] += 1
            tbl_part = c.table_id.split(".", 1)[-1] if "." in c.table_id else ""
            if tbl_part and tbl_part not in slot["matched_tables"]:
                slot["matched_tables"].append(tbl_part)
            label = f"{tbl_part}.{c.name}" if tbl_part else c.name
            if label not in slot["matched_items"]:
                slot["matched_items"].append(label)

        met_hits = (
            await self.session.execute(
                select(MetricMetaModel).where(
                    MetricMetaModel.knowledge_base_id.in_(list(kb_by_id.keys())),
                    or_(*met_conds),
                )
            )
        ).scalars().all()
        for m in met_hits:
            slot = _ensure_slot(m.knowledge_base_id)
            slot["keyword_hits"] += 2
            if m.name not in slot["matched_items"]:
                slot["matched_items"].append(m.name)

        # 2. Vector similarity fallback across other KBs (fault-tolerant)
        vec_terms = terms[:3]
        try:
            vecs = (
                await self.embedding_provider.embed_documents(vec_terms)
                if vec_terms
                else []
            )
            for vec in vecs:
                dist_col = MetadataVectorModel.embedding.cosine_distance(vec).label("distance")
                vec_rows = (
                    await self.session.execute(
                        select(
                            MetadataVectorModel.knowledge_base_id,
                            MetadataVectorModel.table_name,
                            MetadataVectorModel.content,
                            dist_col,
                        )
                        .where(
                            MetadataVectorModel.knowledge_base_id.in_(list(kb_by_id.keys())),
                            dist_col <= 0.45,
                        )
                        .order_by(dist_col)
                        .limit(12)
                    )
                ).all()
                for kb_id, table_name, content, dist in vec_rows:
                    slot = _ensure_slot(kb_id)
                    slot["vector_hits"] += 1
                    dval = float(dist)
                    if dval < slot["best_distance"]:
                        slot["best_distance"] = dval
                    if table_name and table_name not in slot["matched_tables"]:
                        slot["matched_tables"].append(table_name)
                    short_label = str(content).split(":", 1)[0].strip()[:32]
                    if short_label and short_label not in slot["matched_items"]:
                        slot["matched_items"].append(short_label)
        except Exception:
            pass

        ranked = sorted(
            scores.items(),
            key=lambda kv: (
                kv[1]["keyword_hits"] + kv[1]["vector_hits"],
                -kv[1]["best_distance"],
            ),
            reverse=True,
        )
        results: list[dict[str, Any]] = []
        for kb_id, info in ranked[:limit]:
            kb = kb_by_id.get(kb_id)
            if kb is None:
                continue
            results.append(
                {
                    "kb_id": kb.id,
                    "kb_name": kb.name,
                    "description": kb.description,
                    "matched_tables": info["matched_tables"][:4],
                    "matched_items": info["matched_items"][:5],
                }
            )
        return results
