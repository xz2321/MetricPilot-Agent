"""Original prompt templates and structured output models for the SQL Agent."""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from metric_pilot.tools.time_tools import format_current_time_context


def _none_to_empty_str(value: Any) -> str:
    return "" if value is None else str(value)


def _none_to_empty_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(item) for item in value]


class RetrievalPlan(BaseModel):
    """Parallel retrieval queries planned from the user's question."""

    column_queries: list[str] = Field(default_factory=list)
    metric_queries: list[str] = Field(default_factory=list)
    value_terms: list[str] = Field(default_factory=list)

    @field_validator("column_queries", "metric_queries", "value_terms", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        return _none_to_empty_list(value)


class SqlGenerationOutput(BaseModel):
    """Structured SQL generation response with sufficiency gate."""

    status: Literal["ready", "insufficient"]
    sql: str = ""
    explanation: str = ""
    missing_reason: str = ""

    @field_validator("sql", "explanation", "missing_reason", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_empty_str(value)


class SqlCorrectionOutput(BaseModel):
    """Structured SQL correction output."""

    sql: str
    fix_summary: str = ""

    @field_validator("sql", "fix_summary", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_empty_str(value)


PLAN_RETRIEVAL_SYSTEM = """你是 MetricPilot 的检索规划器。请根据用户问题，拆解出用于在元数据知识库中进行混合检索的关键词列表，并严格输出 JSON 对象（不要输出额外说明）。

输出 JSON 格式：
{
  "column_queries": ["用于召回表字段和维度的中文/英文语义词，2~5个"],
  "metric_queries": ["用于召回业务指标和口径的词汇，1~4个"],
  "value_terms": ["可能出现在数据库字段取值中的实体词，如地区名、品牌、渠道、活动名等，0~5个"]
}"""


def build_plan_retrieval_human(
    query: str, kb_name: str, *, current_time: str = ""
) -> str:
    now_text = current_time or format_current_time_context()
    return f"当前系统时间：{now_text}\n当前知识库：{kb_name}\n用户问题：{query}"


GENERATE_SQL_SYSTEM = """你是 MetricPilot 的高级数据分析师与 SQL 专家。请严格依据给定的知识库表结构、主外键关联、指标公式、日期范围和真实枚举值，生成唯一一条只读 SELECT 查询。

必须遵守的规则：
1. 只能使用上下文中列出的表名和字段名，禁止臆造未出现的表或字段。
2. 输出目标方言（{dialect}）兼容的标准单条 SELECT（可使用 CTE WITH 子句），禁止输出多条语句、分号后的附加语句或任何写操作。
3. 表名直接写表名或 `{schema}.表名`，不要引用其他 schema。
4. 优先复用上下文提供的“业务指标口径”公式（注意分母用 NULLIF(..., 0) 防止除零）。
5. 遇到明确相对日期（如“今天/昨天/本周/上周/本月/上个月/近7天”）时，请结合“当前系统时间”推算准确日期范围；若用户仅问“最近/趋势”且未指定年份，或当前知识库为历史周期数据集（如 min_date ~ max_date），请参考表上下文给出的真实日期边界，不要盲目写 CURRENT_DATE。
6. 若现有上下文确实缺少回答该问题所需的关键表、字段或指标，请把 status 设为 "insufficient"，并在 missing_reason 中说明缺少什么，不要硬编 SQL。

严格输出如下 JSON 格式（不要输出 Markdown 之外的废话）：
{{
  "status": "ready" 或 "insufficient",
  "sql": "当 status 为 ready 时的纯 SQL（不带 markdown 反引号）",
  "explanation": "一句话说明查询逻辑与统计口径",
  "missing_reason": "当 status 为 insufficient 时说明缺少的维度或指标"
}}"""


def build_generate_sql_human(
    *,
    query: str,
    kb_name: str,
    dialect: str,
    retrieval_context: str,
    current_time: str = "",
) -> str:
    now_text = current_time or format_current_time_context()
    return (
        f"当前系统时间：{now_text}\n"
        f"知识库：{kb_name}（方言：{dialect}）\n"
        f"用户问题：{query}\n\n"
        f"{retrieval_context}"
    )


CORRECT_SQL_SYSTEM = """你是 MetricPilot 的 SQL 纠错专家。前一次生成的 SQL 在校验或执行阶段报错，请结合报错信息与给定的知识库上下文修复该 SQL。

要求：
1. 仅输出单条只读 {dialect} SELECT 查询，只能使用上下文中出现的表与字段。
2. 严格遵循业务指标公式、主外键 JOIN 条件与 schema（{schema}）约束。

严格输出 JSON 格式：
{{
  "sql": "修复后的纯 SQL（不带 markdown 反引号）",
  "fix_summary": "一句话说明修复了什么问题"
}}"""


def build_correct_sql_human(
    *,
    query: str,
    dialect: str,
    failed_sql: str,
    error_message: str,
    retrieval_context: str,
) -> str:
    return (
        f"用户问题：{query}\n"
        f"目标方言：{dialect}\n"
        f"失败的 SQL：\n{failed_sql}\n\n"
        f"报错信息：\n{error_message}\n\n"
        f"参考元数据上下文：\n{retrieval_context}"
    )
