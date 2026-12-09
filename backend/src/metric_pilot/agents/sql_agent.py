"""Fast-Path LangGraph SQL Agent: plan -> retrieve -> generate -> validate/execute/correct."""

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.runtime import Runtime

from metric_pilot.agents.prompts import (
    CORRECT_SQL_SYSTEM,
    GENERATE_SQL_SYSTEM,
    PLAN_RETRIEVAL_SYSTEM,
    RetrievalPlan,
    SqlCorrectionOutput,
    SqlGenerationOutput,
    build_correct_sql_human,
    build_generate_sql_human,
    build_plan_retrieval_human,
)
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
from metric_pilot.config.logging import get_logger
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

logger = get_logger(__name__)

_CODE_FENCE_RE = re.compile(r"^```(?:json|sql)?\s*|\s*```$", re.IGNORECASE)


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("text")
        ]
        return "\n".join(parts).strip()
    return str(content).strip()


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("LLM output did not contain a valid JSON object")


def _fallback_tokens(query: str) -> list[str]:
    pieces = [p.strip() for p in re.split(r"[\s,，。？！?!、]+", query) if p.strip()]
    return pieces[:5] or [query.strip()]


async def plan_retrieval(state: SqlAgentState, runtime: Runtime[SqlAgentContext]) -> dict[str, Any]:
    """Use one structured LLM call to plan column, metric, and enum value retrieval."""
    writer = runtime.stream_writer
    step = "规划检索"
    writer({"type": "step", "step": step, "status": "running", "model_tier": "fast"})

    query = state["query"].strip()
    kb_name = state.get("knowledge_base_name") or state["knowledge_base_id"]
    llm = runtime.context.get("fast_llm") or runtime.context["llm"]

    try:
        response = await llm.ainvoke(
            [
                SystemMessage(content=PLAN_RETRIEVAL_SYSTEM),
                HumanMessage(content=build_plan_retrieval_human(query, kb_name)),
            ]
        )
        raw = _parse_json_object(_extract_text(response.content))
        plan = RetrievalPlan.model_validate(raw)
        col_q = plan.column_queries or [query]
        met_q = plan.metric_queries or [query]
        val_t = plan.value_terms
    except Exception as exc:
        logger.warning("plan_retrieval_fallback", error=str(exc))
        tokens = _fallback_tokens(query)
        col_q = [query, *tokens]
        met_q = [query, *tokens]
        val_t = tokens

    writer({"type": "step", "step": step, "status": "done", "model_tier": "fast"})
    return {
        "column_queries": col_q,
        "metric_queries": met_q,
        "value_terms": val_t,
    }


async def hybrid_retrieve(
    state: SqlAgentState, runtime: Runtime[SqlAgentContext]
) -> dict[str, Any]:
    """Execute batched hybrid retrieval over PostgreSQL pgvector and pg_trgm."""
    writer = runtime.stream_writer
    step = "混合检索元数据"
    writer({"type": "step", "step": step, "status": "running"})

    retriever = runtime.context["retriever"]
    bundle = await retriever.retrieve(
        kb_id=state["knowledge_base_id"],
        column_queries=state.get("column_queries") or [state["query"]],
        metric_queries=state.get("metric_queries") or [state["query"]],
        value_terms=state.get("value_terms") or [],
    )

    if not bundle.tables:
        writer({"type": "step", "step": step, "status": "done"})
        return {
            "retrieval_context": "",
            "context_sufficient": False,
            "insufficient_reason": "当前知识库中未检索到与问题相关的数据表，请确认问题范围或切换知识库。",
        }

    context_text = bundle.to_prompt_context()
    writer({"type": "step", "step": step, "status": "done"})
    return {
        "retrieval_context": context_text,
        "context_sufficient": True,
        "insufficient_reason": "",
    }


async def generate_sql(state: SqlAgentState, runtime: Runtime[SqlAgentContext]) -> dict[str, Any]:
    """Generate candidate SQL or signal insufficient context."""
    writer = runtime.stream_writer
    if not state.get("context_sufficient", False):
        reason = state.get("insufficient_reason") or "当前上下文不足以回答该问题。"
        writer({"type": "notice", "message": reason})
        return {"context_sufficient": False, "sql": ""}

    step = "生成 SQL"
    writer({"type": "step", "step": step, "status": "running", "model_tier": "fast"})

    dialect = state.get("dialect", "postgres")
    schema = state.get("allowed_schema", "dw")
    kb_name = state.get("knowledge_base_name") or state["knowledge_base_id"]
    llm = runtime.context.get("fast_llm") or runtime.context["llm"]

    response = await llm.ainvoke(
        [
            SystemMessage(content=GENERATE_SQL_SYSTEM.format(dialect=dialect, schema=schema)),
            HumanMessage(
                content=build_generate_sql_human(
                    query=state["query"],
                    kb_name=kb_name,
                    dialect=dialect,
                    retrieval_context=state.get("retrieval_context", ""),
                )
            ),
        ]
    )
    raw = _parse_json_object(_extract_text(response.content))
    parsed = SqlGenerationOutput.model_validate(raw)

    if parsed.status == "insufficient" or not parsed.sql.strip():
        reason = parsed.missing_reason or "当前知识库缺少回答该问题所需的字段或指标。"
        writer({"type": "step", "step": step, "status": "done", "model_tier": "fast"})
        writer({"type": "notice", "message": reason})
        return {
            "context_sufficient": False,
            "insufficient_reason": reason,
            "sql": "",
        }

    clean_sql = _CODE_FENCE_RE.sub("", parsed.sql.strip()).strip()
    writer({"type": "step", "step": step, "status": "done", "model_tier": "fast"})
    writer({"type": "sql", "sql": clean_sql, "explanation": parsed.explanation})
    return {
        "context_sufficient": True,
        "sql": clean_sql,
        "sql_explanation": parsed.explanation,
        "retry_count": state.get("retry_count", 0),
    }


async def validate_and_execute(
    state: SqlAgentState, runtime: Runtime[SqlAgentContext]
) -> dict[str, Any]:
    """Validate SQL AST scope, run EXPLAIN, and execute in a read-only transaction."""
    writer = runtime.stream_writer
    step = "校验并执行 SQL"
    writer({"type": "step", "step": step, "status": "running"})

    dialect = state.get("dialect", "postgres")
    allowed_tables = set(state.get("allowed_tables") or [])
    allowed_schema = state.get("allowed_schema", "dw")
    max_rows = runtime.context["max_rows"]
    executor = runtime.context["query_executor"]

    try:
        validated = validate_and_rewrite_sql(
            state.get("sql", ""),
            dialect=dialect,
            allowed_tables=allowed_tables,
            allowed_schema=allowed_schema,
            max_rows=max_rows,
        )
        await executor.explain(validated.sql)
        result = await executor.execute(
            validated.sql,
            effective_limit=validated.effective_limit,
            check_truncation=validated.check_truncation,
        )
    except Exception as exc:
        logger.info("sql_validation_or_execution_error", error=str(exc))
        writer({"type": "step", "step": step, "status": "retrying"})
        return {"validation_error": str(exc)}

    writer({"type": "step", "step": step, "status": "done"})
    writer(
        {
            "type": "result",
            "columns": result["columns"],
            "rows": result["rows"],
            "row_count": result["row_count"],
            "truncated": result["truncated"],
            "row_limit": result["row_limit"],
            "sql": validated.sql,
            "referenced_tables": validated.referenced_tables,
        }
    )
    return {
        "validation_error": None,
        "sql": validated.sql,
        "result_columns": result["columns"],
        "result_rows": result["rows"],
        "truncated": result["truncated"],
        "row_limit": result["row_limit"],
    }


async def correct_sql(state: SqlAgentState, runtime: Runtime[SqlAgentContext]) -> dict[str, Any]:
    """Ask the LLM to fix the failed SQL using the database or guard error message."""
    writer = runtime.stream_writer
    step = "修正 SQL"
    writer({"type": "step", "step": step, "status": "running", "model_tier": "strong"})

    dialect = state.get("dialect", "postgres")
    schema = state.get("allowed_schema", "dw")
    retry_count = state.get("retry_count", 0) + 1
    llm = runtime.context["llm"]

    response = await llm.ainvoke(
        [
            SystemMessage(content=CORRECT_SQL_SYSTEM.format(dialect=dialect, schema=schema)),
            HumanMessage(
                content=build_correct_sql_human(
                    query=state["query"],
                    dialect=dialect,
                    failed_sql=state.get("sql", ""),
                    error_message=state.get("validation_error") or "未知 SQL 错误",
                    retrieval_context=state.get("retrieval_context", ""),
                )
            ),
        ]
    )
    raw = _parse_json_object(_extract_text(response.content))
    parsed = SqlCorrectionOutput.model_validate(raw)
    fixed_sql = _CODE_FENCE_RE.sub("", parsed.sql.strip()).strip()

    writer({"type": "step", "step": step, "status": "done", "model_tier": "strong"})
    writer(
        {
            "type": "sql",
            "sql": fixed_sql,
            "explanation": parsed.fix_summary,
            "retry": retry_count,
        }
    )
    return {
        "sql": fixed_sql,
        "sql_explanation": parsed.fix_summary,
        "retry_count": retry_count,
        "validation_error": None,
    }


async def fail_sql(state: SqlAgentState, runtime: Runtime[SqlAgentContext]) -> dict[str, Any]:
    """Emit a clean error frame when automatic SQL correction retries are exhausted."""
    writer = runtime.stream_writer
    retries = state.get("retry_count", 0)
    err = state.get("validation_error") or "SQL 执行失败"
    writer({"type": "step", "step": "SQL 失败", "status": "error"})
    writer({"type": "error", "message": f"SQL 执行失败（已自动修正 {retries} 次）：{err}"})
    return {}


def _route_after_generate(state: SqlAgentState) -> str:
    if not state.get("context_sufficient", False) or not state.get("sql"):
        return "end"
    return "validate_and_execute"


def _route_after_validate(state: SqlAgentState) -> str:
    if state.get("validation_error") is None:
        return "end"
    max_retries = state.get("max_retries", 2)
    if state.get("retry_count", 0) < max_retries:
        return "correct_sql"
    return "fail_sql"


def build_sql_agent_graph():
    """Compile and return the Fast-Path SQL Agent StateGraph."""
    builder = StateGraph(state_schema=SqlAgentState, context_schema=SqlAgentContext)
    builder.add_node("plan_retrieval", plan_retrieval)
    builder.add_node("hybrid_retrieve", hybrid_retrieve)
    builder.add_node("generate_sql", generate_sql)
    builder.add_node("validate_and_execute", validate_and_execute)
    builder.add_node("correct_sql", correct_sql)
    builder.add_node("fail_sql", fail_sql)

    builder.add_edge(START, "plan_retrieval")
    builder.add_edge("plan_retrieval", "hybrid_retrieve")
    builder.add_edge("hybrid_retrieve", "generate_sql")
    builder.add_conditional_edges(
        "generate_sql",
        _route_after_generate,
        {"validate_and_execute": "validate_and_execute", "end": END},
    )
    builder.add_conditional_edges(
        "validate_and_execute",
        _route_after_validate,
        {"end": END, "correct_sql": "correct_sql", "fail_sql": "fail_sql"},
    )
    builder.add_edge("correct_sql", "validate_and_execute")
    builder.add_edge("fail_sql", END)
    return builder.compile()


sql_agent_graph = build_sql_agent_graph()
