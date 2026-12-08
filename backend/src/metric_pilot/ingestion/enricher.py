"""LLM-assisted semantic enrichment for profiled tables, columns, and business metrics."""

import json
from typing import Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, field_validator

from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object
from metric_pilot.config.logging import get_logger
from metric_pilot.ingestion.profiler import SuggestedJoin, TableProfile

logger = get_logger(__name__)


def _none_to_str(value: Any) -> str:
    return "" if value is None else str(value)


def _none_to_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(v) for v in value]


class MetricDraft(BaseModel):
    """Editable business metric definition inside a review draft."""

    name: str
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    formula_sql: str = ""
    dependent_columns: list[str] = Field(default_factory=list)
    is_default: bool = False

    @field_validator("name", "description", "formula_sql", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_str(value)

    @field_validator("aliases", "dependent_columns", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        return _none_to_list(value)


class DraftReviewPayload(BaseModel):
    """Complete human-reviewable knowledge base draft payload."""

    publish_mode: Literal["create", "append", "replace"] = "create"
    knowledge_base_id: str | None = None
    knowledge_base_name: str
    knowledge_base_description: str = ""
    tables: list[TableProfile] = Field(default_factory=list)
    metrics: list[MetricDraft] = Field(default_factory=list)
    suggested_joins: list[SuggestedJoin] = Field(default_factory=list)


class _LlmColumnPatch(BaseModel):
    table_name: str
    column_name: str
    role: Literal["pk", "fk", "time", "measure", "dimension"] | None = None
    description: str = ""
    aliases: list[str] = Field(default_factory=list)

    @field_validator("description", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_str(value)

    @field_validator("aliases", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        return _none_to_list(value)


class _LlmTablePatch(BaseModel):
    name: str
    role: Literal["fact", "dimension"] | None = None
    description: str = ""

    @field_validator("description", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_str(value)


class _LlmEnrichOutput(BaseModel):
    knowledge_base_name: str = ""
    knowledge_base_description: str = ""
    tables: list[_LlmTablePatch] = Field(default_factory=list)
    columns: list[_LlmColumnPatch] = Field(default_factory=list)
    metrics: list[MetricDraft] = Field(default_factory=list)

    @field_validator("knowledge_base_name", "knowledge_base_description", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_str(value)


_ENRICH_SYSTEM = """你是 MetricPilot 的数仓元数据建模专家。请根据给定数据表的画像信息（字段名、类型、原始表头、样例值、基数、时间范围和推荐关联关系），生成清晰的中文业务语义标注和常用聚合指标口径。

要求：
1. 只能使用上下文里真实存在的表名和字段名，不要虚构字段。
2. 为每张表、每个字段补充准确的中文 `description` 和 1~3 个常用业务 `aliases`。
3. 推断 2~6 个核心业务指标（`metrics`），`formula_sql` 使用标准聚合表达式（例如 `SUM(table.amount)` 或 `COUNT(DISTINCT table.id)`），并在 `dependent_columns` 中列出 `表名.字段名`。

严格输出 JSON 对象：
{
  "knowledge_base_name": "建议的知识库中文名称",
  "knowledge_base_description": "一句话说明该数据集包含什么业务数据",
  "tables": [{"name": "表名", "role": "fact或dimension", "description": "表业务含义"}],
  "columns": [{"table_name": "表名", "column_name": "字段名", "role": "pk|fk|time|measure|dimension", "description": "字段中文说明", "aliases": ["别名1"]}],
  "metrics": [{"name": "指标名", "aliases": ["别名"], "description": "口径说明", "formula_sql": "SUM(...)", "dependent_columns": ["table.col"], "is_default": true}]
}"""


def _build_default_metrics(profiles: list[TableProfile]) -> list[MetricDraft]:
    metrics: list[MetricDraft] = []
    for table in profiles:
        pk_cols = [c for c in table.columns if c.role == "pk"]
        if pk_cols:
            pk = pk_cols[0]
            metrics.append(
                MetricDraft(
                    name=f"{table.source_name or table.name}记录数",
                    aliases=["总记录数", "条数"],
                    description=f"按主键 {pk.name} 去重统计 {table.name} 的记录数。",
                    formula_sql=f"COUNT(DISTINCT {table.name}.{pk.name})",
                    dependent_columns=[f"{table.name}.{pk.name}"],
                    is_default=len(metrics) == 0,
                )
            )
        for col in table.columns:
            if col.role == "measure" and len(metrics) < 4:
                label = col.original_name or col.description or col.name
                metrics.append(
                    MetricDraft(
                        name=f"{label}合计",
                        aliases=[label],
                        description=f"对 {table.name}.{col.name} 求和汇总。",
                        formula_sql=f"SUM({table.name}.{col.name})",
                        dependent_columns=[f"{table.name}.{col.name}"],
                        is_default=len(metrics) == 0,
                    )
                )
    return metrics


async def enrich_profiles_with_llm(
    profiles: list[TableProfile],
    joins: list[SuggestedJoin],
    llm: BaseChatModel | None,
    *,
    source_name: str,
    knowledge_base_id: str | None = None,
    knowledge_base_name: str | None = None,
    publish_mode: Literal["create", "append", "replace"] = "create",
) -> DraftReviewPayload:
    """Enrich profiled tables/columns/metrics via one LLM call with deterministic offline fallback."""
    default_kb_name = (knowledge_base_name or "").strip() or source_name.rsplit(".", 1)[0]
    default_kb_desc = f"基于 {source_name} 构建的数据分析知识库，包含 {len(profiles)} 张数据表。"

    if llm is None or not profiles:
        return DraftReviewPayload(
            publish_mode=publish_mode,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_name=default_kb_name,
            knowledge_base_description=default_kb_desc,
            tables=profiles,
            metrics=_build_default_metrics(profiles),
            suggested_joins=joins,
        )

    compact_tables = [
        {
            "name": t.name,
            "source_name": t.source_name,
            "role": t.role,
            "row_count": t.row_count,
            "time_column": t.time_column,
            "min_date": t.min_date,
            "max_date": t.max_date,
            "columns": [
                {
                    "name": c.name,
                    "original_name": c.original_name,
                    "data_type": c.data_type,
                    "role": c.role,
                    "cardinality": c.cardinality,
                    "sample_values": c.sample_values[:5],
                }
                for c in t.columns
            ],
        }
        for t in profiles
    ]

    try:
        response = await llm.ainvoke(
            [
                SystemMessage(content=_ENRICH_SYSTEM),
                HumanMessage(
                    content=(
                        f"数据来源：{source_name}\n"
                        f"推荐关联：{json.dumps([j.model_dump() for j in joins], ensure_ascii=False)}\n"
                        f"表结构画像：\n{json.dumps(compact_tables, ensure_ascii=False, default=str)}"
                    )
                ),
            ]
        )
        enriched = _LlmEnrichOutput.model_validate(
            _parse_json_object(_extract_text(response.content))
        )
    except Exception as exc:
        logger.warning("enrich_profiles_fallback", error=str(exc))
        return DraftReviewPayload(
            publish_mode=publish_mode,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_name=default_kb_name,
            knowledge_base_description=default_kb_desc,
            tables=profiles,
            metrics=_build_default_metrics(profiles),
            suggested_joins=joins,
        )

    table_patch_map = {t.name: t for t in enriched.tables}
    col_patch_map = {(c.table_name, c.column_name): c for c in enriched.columns}
    valid_col_ids: set[str] = set()

    updated_tables: list[TableProfile] = []
    for tbl in profiles:
        t_copy = tbl.model_copy(deep=True)
        if t_patch := table_patch_map.get(t_copy.name):
            if t_patch.role:
                t_copy.role = t_patch.role
            if t_patch.description.strip():
                t_copy.description = t_patch.description.strip()

        for col in t_copy.columns:
            valid_col_ids.add(f"{t_copy.name}.{col.name}")
            if c_patch := col_patch_map.get((t_copy.name, col.name)):
                if c_patch.role:
                    col.role = c_patch.role
                if c_patch.description.strip():
                    col.description = c_patch.description.strip()
                merged_aliases = list(dict.fromkeys([*col.aliases, *c_patch.aliases]))
                col.aliases = [a for a in merged_aliases if a and a != col.name][:6]
        updated_tables.append(t_copy)

    valid_metrics: list[MetricDraft] = []
    for metric in enriched.metrics:
        deps = [d for d in metric.dependent_columns if d in valid_col_ids]
        if not metric.name.strip() or not metric.formula_sql.strip() or not deps:
            continue
        valid_metrics.append(
            MetricDraft(
                name=metric.name.strip(),
                aliases=metric.aliases[:5],
                description=metric.description.strip(),
                formula_sql=metric.formula_sql.strip(),
                dependent_columns=deps,
                is_default=metric.is_default,
            )
        )

    if not valid_metrics:
        valid_metrics = _build_default_metrics(updated_tables)

    kb_name_final = (
        (knowledge_base_name or "").strip()
        or enriched.knowledge_base_name.strip()
        or default_kb_name
    )
    kb_desc_final = enriched.knowledge_base_description.strip() or default_kb_desc
    return DraftReviewPayload(
        publish_mode=publish_mode,
        knowledge_base_id=knowledge_base_id,
        knowledge_base_name=kb_name_final,
        knowledge_base_description=kb_desc_final,
        tables=updated_tables,
        metrics=valid_metrics,
        suggested_joins=joins,
    )
