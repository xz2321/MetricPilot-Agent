"""State and runtime context definitions for the Fast-Path SQL Agent."""

from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel

from metric_pilot.db.repositories import QueryExecutor
from metric_pilot.retrieval.retriever import HybridRetriever


class SqlAgentState(TypedDict, total=False):
    """Mutable workflow state passed across LangGraph SQL Agent nodes."""

    query: str
    knowledge_base_id: str
    knowledge_base_name: str
    dialect: Literal["postgres", "mysql", "starrocks", "doris", "clickhouse", "mssql"]
    allowed_tables: list[str]
    allowed_schema: str
    user_id: NotRequired[str]
    is_admin: NotRequired[bool]

    column_queries: list[str]
    metric_queries: list[str]
    value_terms: list[str]
    retrieval_context: str
    retrieval_round: int
    retrieved_tables: list[str]
    table_date_bounds: dict[str, dict[str, str | None]]
    probeable_text_columns: dict[str, dict[str, Any]]

    context_sufficient: bool
    partial_sql: bool
    insufficient_reason: str
    missing_concepts: list[str]
    suggested_alternatives: list[str]
    expanded_context_changed: bool

    sql: str
    sql_explanation: str
    validation_error: str | None
    zero_row_probed: bool
    retry_count: int
    max_retries: int

    result_columns: list[str]
    result_rows: list[dict[str, Any]]
    truncated: bool
    row_limit: int


class SqlAgentContext(TypedDict):
    """Immutable per-run runtime dependencies injected into graph nodes."""

    llm: BaseChatModel
    fast_llm: NotRequired[BaseChatModel]
    retriever: HybridRetriever
    query_executor: QueryExecutor
    max_retries: int
    max_rows: int
