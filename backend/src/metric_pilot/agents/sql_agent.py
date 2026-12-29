"""LangGraph SQL Agent: plan -> retrieve -> generate -> [CRAG expand] -> validate/execute/probe/correct."""

import inspect
import json
import re
from decimal import Decimal
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.runtime import Runtime
from sqlglot import exp
from sqlglot import parse as sqlglot_parse
from sqlglot.errors import ParseError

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
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    format_external_db_error,
    is_external_db_connection_error,
    reraise_if_fatal_llm_error,
)
from metric_pilot.config.logging import get_logger
from metric_pilot.observability.tracing import traced_span
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

logger = get_logger(__name__)

_CODE_FENCE_RE = re.compile(r"^```(?:json|sql)?\s*|\s*```$", re.IGNORECASE)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL | re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_DATE_LITERAL_RE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?")
_YEAR_LITERAL_RE = re.compile(r"^(?:19|20)\d{2}$")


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


def _repair_json_text(text: str) -> str:
    """Repair common LLM JSON defects: raw control chars inside strings and trailing commas."""
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == '"':
                out.append(ch)
                in_string = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    repaired = "".join(out)
    return _TRAILING_COMMA_RE.sub(r"\1", repaired)


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    stripped = raw_text.strip()
    cleaned = _CODE_FENCE_RE.sub("", stripped).strip()
    candidates: list[str] = [cleaned]

    fenced_match = _FENCED_JSON_RE.search(stripped)
    if fenced_match:
        candidates.append(fenced_match.group(1).strip())

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        sliced = cleaned[start : end + 1]
        if sliced not in candidates:
            candidates.append(sliced)

    decoder = json.JSONDecoder()
    last_error: Exception | None = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            last_error = exc
        try:
            parsed, _ = decoder.raw_decode(candidate.lstrip())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            last_error = exc
        repaired = _repair_json_text(candidate)
        try:
            parsed = json.loads(repaired, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            last_error = exc
        try:
            parsed, _ = json.JSONDecoder(strict=False).raw_decode(repaired.lstrip())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            last_error = exc

    if last_error is not None:
        raise last_error
    raise ValueError("LLM output did not contain a valid JSON object")


def _fallback_tokens(query: str) -> list[str]:
    pieces = [p.strip() for p in re.split(r"[\s,，。？！?!、]+", query) if p.strip()]
    return pieces[:5] or [query.strip()]


def _to_sqlglot_read_dialect(dialect: str) -> str:
    d = (dialect or "").strip().lower()
    if d == "mssql":
        return "tsql"
    if d in {"starrocks", "doris"}:
        return "mysql"
    if d in {"postgres", "mysql", "clickhouse"}:
        return d
    return "postgres"


def _extract_where_date_literals(sql: str, dialect: str) -> list[str]:
    """Extract YYYY-MM-DD / YYYY-MM / YYYY literals from WHERE clauses via sqlglot AST."""
    try:
        statements = sqlglot_parse(sql, read=_to_sqlglot_read_dialect(dialect))
    except ParseError:
        return []
    if not statements or statements[0] is None:
        return []

    found: list[str] = []
    seen: set[str] = set()
    for where_node in statements[0].find_all(exp.Where):
        for node in where_node.walk():
            if isinstance(node, exp.Literal) and node.is_string:
                val = str(node.this).strip()
                if _DATE_LITERAL_RE.match(val):
                    token = val[:10] if len(val) >= 10 and val[7:8] == "-" else val[:7]
                    if token not in seen:
                        seen.add(token)
                        found.append(token)
            elif isinstance(node, exp.EQ):
                sides = (node.this, node.expression)
                has_year_expr = any(
                    isinstance(s, (exp.Extract, exp.Year))
                    or (isinstance(s, exp.Anonymous) and s.name.upper() == "YEAR")
                    for s in sides
                )
                if has_year_expr:
                    for s in sides:
                        if isinstance(s, exp.Literal):
                            y_str = str(s.this).strip()
                            if _YEAR_LITERAL_RE.match(y_str) and y_str not in seen:
                                seen.add(y_str)
                                found.append(y_str)
    return found


def _extract_where_string_literals(sql: str, dialect: str) -> list[str]:
    """Extract non-date equality/IN string literals from WHERE clauses for enum probing."""
    try:
        statements = sqlglot_parse(sql, read=_to_sqlglot_read_dialect(dialect))
    except ParseError:
        return []
    if not statements or statements[0] is None:
        return []

    literals: list[str] = []
    seen: set[str] = set()

    def _maybe_add(lit: Any) -> None:
        if not isinstance(lit, exp.Literal) or not lit.is_string:
            return
        val = str(lit.this).strip()
        if not val or len(val) > 80:
            return
        if _DATE_LITERAL_RE.match(val) or val.upper() in {"YYYY-MM", "YYYY-MM-DD", "YYYY"}:
            return
        if val not in seen:
            seen.add(val)
            literals.append(val)

    for where_node in statements[0].find_all(exp.Where):
        for node in where_node.walk():
            if isinstance(node, exp.EQ):
                _maybe_add(node.this)
                _maybe_add(node.expression)
            elif isinstance(node, exp.In):
                for item in node.expressions:
                    _maybe_add(item)
    return literals[:6]


def _escape_like_literal(val: str) -> str:
    return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_probe_patterns(literal: str) -> list[str]:
    """Generate LIKE patterns from the raw literal plus extracted EN/ZH core tokens."""
    val = literal.strip()
    if not val:
        return []
    patterns: list[str] = [f"%{_escape_like_literal(val)}%"]
    tokens = [
        *re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{1,}", val),
        *re.findall(r"[\u4e00-\u9fff]{2,}", val),
    ]
    for tok in tokens:
        if tok == val:
            continue
        pat = f"%{_escape_like_literal(tok)}%"
        if pat not in patterns:
            patterns.append(pat)
        if len(patterns) >= 3:
            break
    if len(patterns) == 1 and re.fullmatch(r"[\u4e00-\u9fff]{4,}", val):
        for sub in (val[:2], val[-2:]):
            pat = f"%{_escape_like_literal(sub)}%"
            if pat not in patterns:
                patterns.append(pat)
    return patterns[:3]


def _extract_where_column_string_filters(
    sql: str, dialect: str, referenced_tables: list[str]
) -> list[tuple[str | None, str, str]]:
    """Extract (resolved_table_or_none, column_name, literal) tuples from WHERE EQ/IN clauses."""
    try:
        statements = sqlglot_parse(sql, read=_to_sqlglot_read_dialect(dialect))
    except ParseError:
        return []
    if not statements or statements[0] is None:
        return []

    stmt = statements[0]
    alias_map: dict[str, str] = {}
    for tbl_node in stmt.find_all(exp.Table):
        real_name = tbl_node.name
        if real_name:
            alias_map[real_name.lower()] = real_name
        if tbl_node.alias:
            alias_map[tbl_node.alias.lower()] = real_name

    results: list[tuple[str | None, str, str]] = []
    seen: set[tuple[str | None, str, str]] = set()

    def _maybe_record(col_expr: Any, lit_expr: Any) -> None:
        if not isinstance(col_expr, exp.Column):
            return
        if not isinstance(lit_expr, exp.Literal) or not lit_expr.is_string:
            return
        val = str(lit_expr.this).strip()
        if not val or len(val) > 80:
            return
        if _DATE_LITERAL_RE.match(val) or val.upper() in {"YYYY-MM", "YYYY-MM-DD", "YYYY"}:
            return
        col_name = col_expr.name
        if not col_name:
            return
        tbl_ref = col_expr.table
        if tbl_ref:
            resolved_tbl: str | None = alias_map.get(tbl_ref.lower(), tbl_ref)
        elif len(referenced_tables) == 1:
            resolved_tbl = referenced_tables[0]
        else:
            resolved_tbl = None
        entry = (resolved_tbl, col_name, val)
        if entry not in seen:
            seen.add(entry)
            results.append(entry)

    for where_node in stmt.find_all(exp.Where):
        for node in where_node.walk():
            if isinstance(node, exp.EQ):
                _maybe_record(node.this, node.expression)
                _maybe_record(node.expression, node.this)
            elif isinstance(node, exp.In) and isinstance(node.this, exp.Column):
                for item in node.expressions:
                    _maybe_record(node.this, item)
    return results[:4]


def _date_token_bounds(token: str) -> tuple[str, str]:
    if len(token) == 4 and _YEAR_LITERAL_RE.match(token):
        return f"{token}-01-01", f"{token}-12-31"
    if len(token) == 7:
        return f"{token}-01", f"{token}-31"
    return token[:10], token[:10]


def _is_effectively_empty_result(
    sql: str, dialect: str, result: dict[str, Any]
) -> bool:
    """Return True when SQL yields 0 rows or a single all-NULL / filtered zero-count aggregate row."""
    row_count = result.get("row_count", 0)
    if row_count == 0:
        return True
    if row_count != 1:
        return False

    rows = result.get("rows") or []
    if len(rows) != 1 or not isinstance(rows[0], dict) or not rows[0]:
        return False

    vals = list(rows[0].values())
    if all(v is None for v in vals):
        return True

    if all(
        v is None
        or (not isinstance(v, bool) and isinstance(v, (int, float, Decimal)) and v == 0)
        for v in vals
    ):
        try:
            statements = sqlglot_parse(sql, read=_to_sqlglot_read_dialect(dialect))
        except ParseError:
            return False
        if not statements or statements[0] is None:
            return False
        stmt = statements[0]
        if not isinstance(stmt, exp.Select):
            stmt = stmt.find(exp.Select)
        if stmt is None:
            return False
        has_group = stmt.args.get("group") is not None
        has_agg = any(isinstance(e.find(exp.AggFunc), exp.AggFunc) for e in stmt.expressions)
        has_where = stmt.find(exp.Where) is not None
        return (not has_group) and has_agg and has_where

    return False


def _detect_date_out_of_bounds(
    sql: str,
    dialect: str,
    table_date_bounds: dict[str, dict[str, str | None]],
    referenced_tables: list[str],
) -> str | None:
    """Return a clear date-boundary notice if all queried WHERE dates fall outside table ranges."""
    date_tokens = _extract_where_date_literals(sql, dialect)
    if not date_tokens or not table_date_bounds:
        return None

    candidate_names = [t for t in referenced_tables if t in table_date_bounds]
    if not candidate_names:
        candidate_names = list(table_date_bounds.keys())

    bounded: list[tuple[str, str, str, str]] = []
    for tname in candidate_names:
        info = table_date_bounds.get(tname) or {}
        min_d = info.get("min_date")
        max_d = info.get("max_date")
        if min_d and max_d:
            bounded.append((tname, info.get("time_column") or "日期", min_d, max_d))

    if not bounded:
        return None

    overall_min = min(item[2] for item in bounded)
    overall_max = max(item[3] for item in bounded)
    token_spans = [_date_token_bounds(tok) for tok in date_tokens]

    all_after = all(start > overall_max for start, _ in token_spans)
    all_before = all(end < overall_min for _, end in token_spans)
    if not all_after and not all_before:
        return None

    range_desc = "；".join(
        f"{tname}（{tcol}: {min_d} ~ {max_d}）"
        for tname, tcol, min_d, max_d in bounded[:4]
    )
    return (
        f"SQL 执行成功但未命中任何数据：查询条件中的时间范围（{', '.join(date_tokens)}）"
        f"超出了当前知识库数据覆盖周期（{range_desc}）。"
    )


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
        reraise_if_fatal_llm_error(exc)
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
    retrieve_kwargs: dict[str, Any] = {
        "kb_id": state["knowledge_base_id"],
        "column_queries": state.get("column_queries") or [state["query"]],
        "metric_queries": state.get("metric_queries") or [state["query"]],
        "value_terms": state.get("value_terms") or [],
    }
    if "user_query" in inspect.signature(retriever.retrieve).parameters:
        retrieve_kwargs["user_query"] = state["query"]
    with traced_span(
        "sql.retrieve",
        attributes={"mp.agent": "sql_agent", "mp.kb_id": state["knowledge_base_id"]},
    ):
        bundle = await retriever.retrieve(**retrieve_kwargs)

    degraded_notice = str(getattr(bundle, "degraded_notice", "") or "").strip()
    golden_hits = list(getattr(bundle, "golden_examples", None) or [])
    if degraded_notice:
        writer(
            {
                "type": "step",
                "step": step,
                "intent": "向量降级关键词检索",
                "status": "done",
            }
        )
        writer(
            {
                "type": "notice",
                "kind": "embedding_degraded",
                "message": degraded_notice,
            }
        )
    elif golden_hits:
        writer(
            {
                "type": "step",
                "step": step,
                "intent": f"命中 {len(golden_hits)} 条黄金案例",
                "status": "done",
            }
        )
    else:
        writer({"type": "step", "step": step, "status": "done"})

    if not bundle.tables:
        return {
            "retrieval_context": "",
            "retrieval_round": 0,
            "retrieved_tables": [],
            "table_date_bounds": {},
            "probeable_text_columns": {},
            "context_sufficient": False,
            "insufficient_reason": "当前知识库中未检索到与问题相关的数据表，请确认问题范围或切换知识库。",
        }

    context_text = bundle.to_prompt_context()
    return {
        "retrieval_context": context_text,
        "retrieval_round": 0,
        "retrieved_tables": bundle.table_names,
        "table_date_bounds": bundle.table_date_bounds,
        "probeable_text_columns": bundle.probeable_text_columns,
        "context_sufficient": True,
        "insufficient_reason": "",
    }


async def generate_sql(state: SqlAgentState, runtime: Runtime[SqlAgentContext]) -> dict[str, Any]:
    """Generate candidate SQL or signal insufficient context for CRAG expansion."""
    writer = runtime.stream_writer
    if not state.get("context_sufficient", False):
        return {"context_sufficient": False, "sql": ""}

    retrieval_round = state.get("retrieval_round", 0)
    use_strong = retrieval_round >= 1
    model_tier = "strong" if use_strong else "fast"
    step = "补充后生成 SQL" if use_strong else "生成 SQL"
    writer({"type": "step", "step": step, "status": "running", "model_tier": model_tier})

    dialect = state.get("dialect", "postgres")
    schema = state.get("allowed_schema", "dw")
    kb_name = state.get("knowledge_base_name") or state["knowledge_base_id"]
    llm = (
        runtime.context["llm"]
        if use_strong
        else (runtime.context.get("fast_llm") or runtime.context["llm"])
    )

    with traced_span(
        "sql.generate",
        attributes={"mp.agent": "sql_agent", "mp.model_tier": model_tier, "mp.dialect": dialect},
    ):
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
        writer({"type": "step", "step": step, "status": "done", "model_tier": model_tier})
        return {
            "context_sufficient": False,
            "partial_sql": False,
            "insufficient_reason": reason,
            "missing_concepts": parsed.missing_concepts[:5],
            "suggested_alternatives": parsed.suggested_alternatives[:3],
            "sql": "",
        }

    clean_sql = _CODE_FENCE_RE.sub("", parsed.sql.strip()).strip()
    writer({"type": "step", "step": step, "status": "done", "model_tier": model_tier})

    if parsed.status == "partial":
        reason = (
            parsed.missing_reason
            or "当前知识库仅包含部分所需字段，已先查询可统计部分的数据。"
        )
        if retrieval_round >= 1:
            writer({"type": "sql", "sql": clean_sql, "explanation": parsed.explanation})
        return {
            "context_sufficient": True,
            "partial_sql": True,
            "sql": clean_sql,
            "sql_explanation": parsed.explanation,
            "insufficient_reason": reason,
            "missing_concepts": parsed.missing_concepts[:5],
            "suggested_alternatives": parsed.suggested_alternatives[:3],
            "retry_count": state.get("retry_count", 0),
        }

    writer({"type": "sql", "sql": clean_sql, "explanation": parsed.explanation})
    return {
        "context_sufficient": True,
        "partial_sql": False,
        "insufficient_reason": "",
        "sql": clean_sql,
        "sql_explanation": parsed.explanation,
        "retry_count": state.get("retry_count", 0),
    }


async def expand_retrieve(
    state: SqlAgentState, runtime: Runtime[SqlAgentContext]
) -> dict[str, Any]:
    """Corrective Retrieval (CRAG): broaden metadata recall using missing concepts and full-KB fallback."""
    writer = runtime.stream_writer
    step = "补充扩召回元数据"
    writer({"type": "step", "step": step, "status": "running"})

    retriever = runtime.context["retriever"]
    missing = list(state.get("missing_concepts") or [])
    col_q = list(state.get("column_queries") or [state["query"]])
    met_q = list(state.get("metric_queries") or [state["query"]])
    val_t = list(state.get("value_terms") or [])

    expand_fn = getattr(retriever, "retrieve_expanded", None)
    if callable(expand_fn):
        bundle = await expand_fn(
            kb_id=state["knowledge_base_id"],
            query=state["query"],
            column_queries=col_q,
            metric_queries=met_q,
            value_terms=val_t,
            missing_concepts=missing,
        )
    else:
        merged_cols = list(dict.fromkeys([*col_q, *missing, state["query"]]))
        merged_metrics = list(dict.fromkeys([*met_q, *missing]))
        merged_vals = list(dict.fromkeys([*val_t, *missing]))
        bundle = await retriever.retrieve(
            kb_id=state["knowledge_base_id"],
            column_queries=merged_cols,
            metric_queries=merged_metrics,
            value_terms=merged_vals,
        )

    prev_context = state.get("retrieval_context", "")
    new_context = bundle.to_prompt_context() if bundle.tables else ""
    changed = bool(bundle.tables and new_context != prev_context)
    next_round = state.get("retrieval_round", 0) + 1

    degraded_notice = str(getattr(bundle, "degraded_notice", "") or "").strip()
    if degraded_notice:
        writer(
            {
                "type": "step",
                "step": step,
                "intent": "向量降级关键词检索",
                "status": "done",
            }
        )
        writer(
            {
                "type": "notice",
                "kind": "embedding_degraded",
                "message": degraded_notice,
            }
        )
    else:
        writer({"type": "step", "step": step, "status": "done"})
    if not changed:
        if state.get("partial_sql", False) and state.get("sql"):
            writer(
                {
                    "type": "sql",
                    "sql": state["sql"],
                    "explanation": state.get("sql_explanation", ""),
                }
            )
            return {
                "retrieval_round": next_round,
                "expanded_context_changed": False,
                "context_sufficient": True,
            }
        return {
            "retrieval_round": next_round,
            "expanded_context_changed": False,
            "context_sufficient": False,
        }

    return {
        "retrieval_context": new_context,
        "retrieval_round": next_round,
        "retrieved_tables": bundle.table_names,
        "table_date_bounds": bundle.table_date_bounds,
        "probeable_text_columns": bundle.probeable_text_columns,
        "expanded_context_changed": True,
        "context_sufficient": True,
    }


async def _build_insufficient_notice_payload(
    state: SqlAgentState, runtime: Runtime[SqlAgentContext]
) -> dict[str, Any]:
    reason = (
        state.get("insufficient_reason") or "当前知识库缺少回答该问题所需的数据表、字段或指标。"
    ).strip()
    bounds = state.get("table_date_bounds") or {}
    bounded = [
        f"{tname}（{info['min_date']} ~ {info['max_date']}）"
        for tname, info in bounds.items()
        if info.get("min_date") and info.get("max_date")
    ]
    message = reason
    if bounded and "~" not in reason:
        message = f"{reason}\n\n当前知识库可用数据周期：{'；'.join(bounded[:4])}。"

    suggested_kbs: list[dict[str, Any]] = []
    alt_fn = getattr(runtime.context["retriever"], "find_alternative_kbs", None)
    if callable(alt_fn):
        try:
            try:
                suggested_kbs = list(
                    await alt_fn(
                        exclude_kb_id=state["knowledge_base_id"],
                        query=state["query"],
                        missing_concepts=list(state.get("missing_concepts") or []),
                        user_id=state.get("user_id"),
                        is_admin=bool(state.get("is_admin", False)),
                    )
                )
            except TypeError:
                suggested_kbs = list(
                    await alt_fn(
                        exclude_kb_id=state["knowledge_base_id"],
                        query=state["query"],
                        missing_concepts=list(state.get("missing_concepts") or []),
                    )
                )
        except Exception as exc:
            logger.warning("cross_kb_probe_skipped", error=str(exc))
            suggested_kbs = []

    if suggested_kbs:
        kb_labels = "、".join(
            f"「{item['kb_name']}」"
            for item in suggested_kbs[:3]
            if isinstance(item, dict) and item.get("kb_name")
        )
        if kb_labels:
            message = (
                f"{message}\n\n另外，在其他知识库中检测到可能相关的数据：{kb_labels}，可直接点击下方按钮切换重查。"
            )

    return {
        "type": "notice",
        "message": message,
        "missing_concepts": list(state.get("missing_concepts") or []),
        "suggested_alternatives": list(state.get("suggested_alternatives") or [])[:3],
        "suggested_kbs": suggested_kbs,
        "can_upload_data": True,
        "original_query": state["query"],
    }


async def emit_insufficient(
    state: SqlAgentState, runtime: Runtime[SqlAgentContext]
) -> dict[str, Any]:
    """Emit structured insufficiency notice with data bounds, cross-KB hits, and alternatives."""
    payload = await _build_insufficient_notice_payload(state, runtime)
    runtime.stream_writer(payload)
    return {"context_sufficient": False}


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
        with traced_span(
            "sql.execute",
            attributes={"mp.agent": "sql_agent", "mp.dialect": dialect},
        ):
            await executor.explain(validated.sql)
            result = await executor.execute(
                validated.sql,
                effective_limit=validated.effective_limit,
                check_truncation=validated.check_truncation,
            )
    except Exception as exc:
        if (
            isinstance(exc, ExternalDbFriendlyError) and exc.is_connection_error
        ) or is_external_db_connection_error(exc):
            friendly = (
                exc.user_message
                if isinstance(exc, ExternalDbFriendlyError)
                else format_external_db_error(exc, dialect=dialect)
            )
            logger.warning("external_db_fatal_error", error=friendly)
            writer({"type": "step", "step": step, "status": "error"})
            writer({"type": "error", "message": friendly})
            return {"validation_error": None}
        logger.info("sql_validation_or_execution_error", error=str(exc))
        writer({"type": "step", "step": step, "status": "retrying"})
        return {"validation_error": str(exc)}

    date_boundary_notice: str | None = None
    effectively_empty = _is_effectively_empty_result(validated.sql, dialect, result)
    if effectively_empty and not state.get("zero_row_probed", False):
        date_boundary_notice = _detect_date_out_of_bounds(
            validated.sql,
            dialect,
            state.get("table_date_bounds") or {},
            validated.referenced_tables,
        )
        if date_boundary_notice is None and state.get("retry_count", 0) < state.get(
            "max_retries", 2
        ):
            literals = _extract_where_string_literals(validated.sql, dialect)
            if literals:
                retriever = runtime.context["retriever"]
                try:
                    probe_bundle = await retriever.retrieve(
                        kb_id=state["knowledge_base_id"],
                        column_queries=[],
                        metric_queries=[],
                        value_terms=literals,
                        top_k_values=12,
                        enum_similarity_threshold=0.15,  # type: ignore[call-arg]
                    )
                except TypeError:
                    probe_bundle = await retriever.retrieve(
                        kb_id=state["knowledge_base_id"],
                        column_queries=[],
                        metric_queries=[],
                        value_terms=literals,
                        top_k_values=12,
                    )
                lit_set = set(literals)
                exact_matched_lits = {
                    mv.value_text
                    for mv in probe_bundle.matched_values
                    if mv.value_text in lit_set
                }
                if lit_set.issubset(exact_matched_lits):
                    alt_enums = []
                else:
                    alt_enums = [
                        mv
                        for mv in probe_bundle.matched_values
                        if mv.value_text not in lit_set
                    ]
                if alt_enums:
                    enum_hints = "、".join(
                        f"{mv.table_name}.{mv.column_name}='{mv.value_text}'"
                        for mv in alt_enums[:8]
                    )
                    writer(
                        {
                            "type": "step",
                            "step": "排查空结果枚举值",
                            "status": "retrying",
                        }
                    )
                    return {
                        "validation_error": (
                            f"SQL 执行成功但未命中任何有效数据。检测到过滤条件可能与真实枚举值不完全匹配，"
                            f"数据库中最相近的真实取值为：{enum_hints}。"
                            f"请优先使用这些真实枚举值修正 WHERE 条件。"
                        ),
                        "zero_row_probed": True,
                    }

            if callable(getattr(executor, "probe_similar_values", None)):
                probeable = state.get("probeable_text_columns") or {}
                col_filters = _extract_where_column_string_filters(
                    validated.sql, dialect, validated.referenced_tables
                )
                live_hints: list[str] = []
                probed_cols: set[tuple[str, str]] = set()
                for tbl_name, col_name, literal in col_filters:
                    meta: dict[str, Any] | None = None
                    if tbl_name:
                        meta = probeable.get(f"{tbl_name.lower()}.{col_name.lower()}")
                    else:
                        matches = [
                            info
                            for info in probeable.values()
                            if str(info.get("column", "")).lower() == col_name.lower()
                        ]
                        if len(matches) == 1:
                            meta = matches[0]
                    if meta is None:
                        continue
                    target_pair = (str(meta["table"]), str(meta["column"]))
                    if target_pair in probed_cols:
                        continue
                    probed_cols.add(target_pair)
                    patterns = _build_probe_patterns(literal)
                    if not patterns:
                        continue
                    try:
                        found_vals = await executor.probe_similar_values(
                            target_pair[0],
                            target_pair[1],
                            patterns,
                            row_count=int(meta.get("row_count") or 0),
                            limit=8,
                            probe_timeout_ms=1500,
                        )
                    except Exception:
                        found_vals = []
                    if literal in found_vals:
                        continue
                    for val in found_vals:
                        if val != literal:
                            live_hints.append(
                                f"{target_pair[0]}.{target_pair[1]}='{val}'"
                            )
                    if len(probed_cols) >= 2:
                        break

                if live_hints:
                    writer(
                        {
                            "type": "step",
                            "step": "采样排查高基数文本列",
                            "status": "retrying",
                        }
                    )
                    return {
                        "validation_error": (
                            f"SQL 执行成功但未命中任何有效数据。采样排查文本维度列后发现数据库中相近的真实取值为："
                            f"{'、'.join(live_hints[:8])}。请优先使用这些真实取值修正 WHERE 条件。"
                        ),
                        "zero_row_probed": True,
                    }

    rows_out = result["rows"]
    row_count_out = result["row_count"]
    if date_boundary_notice and effectively_empty:
        rows_out = []
        row_count_out = 0

    writer({"type": "step", "step": step, "status": "done"})
    writer(
        {
            "type": "result",
            "columns": result["columns"],
            "rows": rows_out,
            "row_count": row_count_out,
            "truncated": result["truncated"],
            "row_limit": result["row_limit"],
            "sql": validated.sql,
            "referenced_tables": validated.referenced_tables,
        }
    )
    if date_boundary_notice:
        writer(
            {
                "type": "notice",
                "message": date_boundary_notice,
                "can_upload_data": True,
                "original_query": state["query"],
            }
        )
    elif state.get("partial_sql", False):
        partial_notice = await _build_insufficient_notice_payload(state, runtime)
        writer(partial_notice)
    return {
        "validation_error": None,
        "zero_row_probed": True if effectively_empty else state.get("zero_row_probed", False),
        "sql": validated.sql,
        "result_columns": result["columns"],
        "result_rows": rows_out,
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
    if state.get("partial_sql", False) and state.get("sql"):
        if state.get("retrieval_round", 0) < 1:
            return "expand_retrieve"
        return "validate_and_execute"
    if state.get("context_sufficient", False) and state.get("sql"):
        return "validate_and_execute"
    if state.get("retrieval_round", 0) < 1:
        return "expand_retrieve"
    return "emit_insufficient"


def _route_after_expand(state: SqlAgentState) -> str:
    if state.get("expanded_context_changed", False):
        return "generate_sql"
    if state.get("partial_sql", False) and state.get("sql"):
        return "validate_and_execute"
    return "emit_insufficient"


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
    builder.add_node("expand_retrieve", expand_retrieve)
    builder.add_node("emit_insufficient", emit_insufficient)
    builder.add_node("validate_and_execute", validate_and_execute)
    builder.add_node("correct_sql", correct_sql)
    builder.add_node("fail_sql", fail_sql)

    builder.add_edge(START, "plan_retrieval")
    builder.add_edge("plan_retrieval", "hybrid_retrieve")
    builder.add_edge("hybrid_retrieve", "generate_sql")
    builder.add_conditional_edges(
        "generate_sql",
        _route_after_generate,
        {
            "validate_and_execute": "validate_and_execute",
            "expand_retrieve": "expand_retrieve",
            "emit_insufficient": "emit_insufficient",
        },
    )
    builder.add_conditional_edges(
        "expand_retrieve",
        _route_after_expand,
        {
            "generate_sql": "generate_sql",
            "validate_and_execute": "validate_and_execute",
            "emit_insufficient": "emit_insufficient",
        },
    )
    builder.add_edge("emit_insufficient", END)
    builder.add_conditional_edges(
        "validate_and_execute",
        _route_after_validate,
        {"end": END, "correct_sql": "correct_sql", "fail_sql": "fail_sql"},
    )
    builder.add_edge("correct_sql", "validate_and_execute")
    builder.add_edge("fail_sql", END)
    return builder.compile()


sql_agent_graph = build_sql_agent_graph()
