"""Hybrid PostgreSQL metadata retriever combining pgvector HNSW and pg_trgm enum matching."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.db.models import (
    ColumnMetaModel,
    EnumValueIndexModel,
    MetadataVectorModel,
    MetricMetaModel,
    TableMetaModel,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider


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


@dataclass
class RetrievalBundle:
    """Complete schema, metric, join, and enum context assembled for SQL generation."""

    tables: list[RetrievedTable]
    metrics: list[RetrievedMetric]
    join_edges: list[JoinEdge]
    matched_values: list[MatchedEnumValue]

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
    ) -> RetrievalBundle:
        clean_col_queries = [q.strip() for q in column_queries if q and q.strip()]
        clean_metric_queries = [q.strip() for q in metric_queries if q and q.strip()]
        clean_value_terms = [t.strip() for t in value_terms if t and t.strip()]

        unique_texts = list(dict.fromkeys([*clean_col_queries, *clean_metric_queries]))
        embeddings = (
            await self.embedding_provider.embed_documents(unique_texts) if unique_texts else []
        )
        vec_by_text = dict(zip(unique_texts, embeddings, strict=True))

        # 1. Vector similarity search for columns & tables
        candidate_col_ids: dict[str, float] = {}
        candidate_table_ids: set[str] = set()
        for q in clean_col_queries:
            vec = vec_by_text[q]
            dist_col = MetadataVectorModel.embedding.cosine_distance(vec).label("distance")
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
                    if entity_id not in candidate_col_ids or score < candidate_col_ids[entity_id]:
                        candidate_col_ids[entity_id] = score
                elif entity_type == "table":
                    candidate_table_ids.add(entity_id)

        # 2. Vector similarity search for metrics
        candidate_metric_ids: dict[str, float] = {}
        for q in clean_metric_queries:
            vec = vec_by_text[q]
            dist_col = MetadataVectorModel.embedding.cosine_distance(vec).label("distance")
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

        # 3. Trigram / ILIKE enum value search
        matched_values: list[MatchedEnumValue] = []
        if clean_value_terms:
            conditions = []
            similarity_exprs = []
            for term in clean_value_terms[:8]:
                conditions.append(EnumValueIndexModel.value_text.ilike(f"%{term}%"))
                conditions.append(func.similarity(EnumValueIndexModel.value_text, term) >= 0.25)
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
        if candidate_metric_ids:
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
        ordered_col_ids = sorted(candidate_col_ids, key=lambda cid: candidate_col_ids[cid])[
            : top_k_columns + 16
        ]
        columns_by_id: dict[str, ColumnMetaModel] = {}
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
            )

        # 6. Expand PK/FK columns and fetch all tables in two batched IN queries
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

        # Also include columns from tables that were matched directly at table level
        table_rows = (
            await self.session.execute(
                select(TableMetaModel)
                .where(
                    TableMetaModel.knowledge_base_id == kb_id,
                    TableMetaModel.id.in_(list(candidate_table_ids)),
                )
                .order_by(TableMetaModel.name)
            )
        ).scalars().all()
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

        return RetrievalBundle(
            tables=tables,
            metrics=metrics,
            join_edges=join_edges,
            matched_values=matched_values,
        )
