"""Multi-Agent LangGraph Orchestrator with HITL clarification, Fast Path, and parallel specialists."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from metric_pilot.agents.analysis_agent import run_analysis_and_viz_async
from metric_pilot.agents.autonomous_agent import run_autonomous_diagnosis
from metric_pilot.agents.mcp_agent import run_mcp_react_agent
from metric_pilot.agents.orchestrator_prompts import (
    MCP_FALLBACK_GATE_SYSTEM,
    SUPERVISOR_SYSTEM,
    SYNTHESIZER_SYSTEM,
    McpFallbackGateOutput,
    SupervisorDecision,
    SynthesizerOutput,
    build_mcp_fallback_gate_human,
    build_supervisor_human,
    build_synthesizer_human,
)
from metric_pilot.agents.report_agent import run_report_pipeline
from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object, sql_agent_graph
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
from metric_pilot.analytics.charts import detect_custom_chart_request
from metric_pilot.config.errors import reraise_if_fatal_llm_error
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.repositories import MetadataRepository
from metric_pilot.mcp.client import McpClientManager, McpServerConfig
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.retrieval.retriever import PgHybridRetriever
from metric_pilot.security.data_policy import PolicyEnforcedQueryExecutor, load_user_kb_policies
from metric_pilot.tools.time_tools import execute_builtin_tool

logger = get_logger(__name__)


def _extract_chunk_text(content: Any) -> str:
    """Extract raw text from a streaming LLM chunk without stripping whitespace."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("text")
        )
    return str(content)


class _JsonFieldStreamExtractor:
    """Incrementally extracts and unescapes a target string field from streamed JSON chunks."""

    def __init__(self, field_name: str = "answer_markdown") -> None:
        self._needle = f'"{field_name}"'
        self._buffer = ""
        self._mode: Literal["search_key", "search_colon", "search_quote", "in_value", "done"] = (
            "search_key"
        )
        self._escape = False
        self._unicode_buf: str | None = None

    def feed(self, chunk: str) -> str:
        if not chunk or self._mode == "done":
            return ""
        self._buffer += chunk
        out: list[str] = []

        while self._buffer and self._mode != "done":
            if self._mode == "search_key":
                idx = self._buffer.find(self._needle)
                if idx == -1:
                    keep = len(self._needle) - 1
                    if len(self._buffer) > keep:
                        self._buffer = self._buffer[-keep:]
                    break
                self._buffer = self._buffer[idx + len(self._needle) :]
                self._mode = "search_colon"
            elif self._mode == "search_colon":
                stripped = self._buffer.lstrip()
                if not stripped:
                    self._buffer = ""
                    break
                if stripped[0] == ":":
                    self._buffer = stripped[1:]
                    self._mode = "search_quote"
                else:
                    self._buffer = stripped
                    self._mode = "search_key"
            elif self._mode == "search_quote":
                stripped = self._buffer.lstrip()
                if not stripped:
                    self._buffer = ""
                    break
                if stripped[0] == '"':
                    self._buffer = stripped[1:]
                    self._mode = "in_value"
                else:
                    self._mode = "done"
                    break
            elif self._mode == "in_value":
                i = 0
                buf = self._buffer
                while i < len(buf):
                    ch = buf[i]
                    i += 1
                    if self._unicode_buf is not None:
                        self._unicode_buf += ch
                        if len(self._unicode_buf) == 4:
                            try:
                                out.append(chr(int(self._unicode_buf, 16)))
                            except ValueError:
                                out.append(self._unicode_buf)
                            self._unicode_buf = None
                        continue
                    if self._escape:
                        self._escape = False
                        if ch == "n":
                            out.append("\n")
                        elif ch == "r":
                            out.append("\r")
                        elif ch == "t":
                            out.append("\t")
                        elif ch == "b":
                            out.append("\b")
                        elif ch == "f":
                            out.append("\f")
                        elif ch == "u":
                            self._unicode_buf = ""
                        else:
                            out.append(ch)
                        continue
                    if ch == "\\":
                        self._escape = True
                    elif ch == '"':
                        self._mode = "done"
                        break
                    else:
                        out.append(ch)
                self._buffer = buf[i:]
                break

        return "".join(out)


SqlRunnerFn = Callable[
    [str, "OrchestratorState", Callable[[dict[str, Any]], None]],
    Awaitable[dict[str, Any]],
]


class OrchestratorState(TypedDict, total=False):
    """Persisted multi-agent orchestrator state across turns and HITL interrupts."""

    query: str
    knowledge_base_id: str
    knowledge_base_name: str
    catalog_summary: str
    conversation_history: list[dict[str, str]]
    user_id: NotRequired[str]
    is_admin: NotRequired[bool]
    user_department_ids: NotRequired[list[str]]

    mcp_config: dict[str, Any] | None
    enabled_mcp_tools: list[str]

    allow_clarification: bool
    clarification_round: int
    max_clarification_rounds: int
    report_mode: bool
    autonomous_mode: bool

    intent: str
    rewritten_query: str
    ambiguity_level: str
    assumption_note: str
    clarification_question: str
    clarification_options: list[str]
    sub_queries: list[str]
    builtin_tool_calls: list[dict[str, Any]]
    use_mcp: bool
    direct_reply: str

    sql_results: list[dict[str, Any]]
    mcp_result: dict[str, Any]
    analytics_summary: dict[str, Any]
    chart_spec: dict[str, Any]
    report_payload: dict[str, Any]
    final_answer: str
    follow_up_suggestions: list[str]


class OrchestratorContext(TypedDict):
    """Per-run runtime dependencies injected into orchestrator nodes."""

    llm: BaseChatModel
    fast_llm: NotRequired[BaseChatModel]
    sql_runner: SqlRunnerFn
    mcp_client: McpClientManager
    mcp_configs: NotRequired[list[McpServerConfig]]
    max_clarification_rounds: int


def _resolve_runtime_mcp_configs(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> list[McpServerConfig]:
    """Resolve active MCP server configs from runtime context (preferred) or legacy state."""
    ctx_configs = list(runtime.context.get("mcp_configs") or [])
    if ctx_configs:
        return [c for c in ctx_configs if c.enabled_tools]
    mcp_raw = state.get("mcp_config")
    if mcp_raw:
        cfg = McpServerConfig.model_validate(mcp_raw)
        if cfg.enabled_tools:
            return [cfg]
    return []


def make_sql_runner(
    db_manager: DatabaseManager,
    embedding_provider: EmbeddingProvider,
    llm: BaseChatModel,
    settings: Settings,
    *,
    fast_llm: BaseChatModel | None = None,
) -> SqlRunnerFn:
    """Build an isolated per-subquery SQL Agent runner safe for asyncio.gather concurrency."""

    async def _run_sub_query(
        sub_query: str,
        state: OrchestratorState,
        stream_writer: Callable[[dict[str, Any]], None],
    ) -> dict[str, Any]:
        kb_id = state["knowledge_base_id"]
        async with db_manager.session() as meta_session, db_manager.session() as dw_session:
            repo = MetadataRepository(meta_session)
            scope = await repo.get_knowledge_base_scope(kb_id)
            if scope is None:
                return {"sub_query": sub_query, "error": f"知识库 {kb_id!r} 不存在"}

            retriever = PgHybridRetriever(meta_session, embedding_provider)
            executor: Any = resolve_query_executor(scope, dw_session, settings)
            rls_rules, mask_rules = await load_user_kb_policies(
                meta_session,
                scope.id,
                user_id=state.get("user_id") or None,
                is_admin=bool(state.get("is_admin", False)),
                user_department_ids=state.get("user_department_ids") or [],
            )
            if rls_rules or mask_rules:
                executor = PolicyEnforcedQueryExecutor(
                    executor,
                    dialect=scope.dialect,
                    rls_rules=rls_rules,
                    mask_rules=mask_rules,
                )
            dialect_val = (
                scope.dialect
                if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
                else "postgres"
            )
            sql_state = SqlAgentState(
                query=sub_query,
                knowledge_base_id=scope.id,
                knowledge_base_name=scope.name,
                dialect=dialect_val,  # type: ignore[typeddict-item]
                allowed_tables=sorted(scope.allowed_tables),
                allowed_schema=scope.schema_name,
                user_id=state.get("user_id", ""),
                is_admin=bool(state.get("is_admin", False)),
                max_retries=settings.max_sql_retries,
                retry_count=0,
            )
            sql_ctx = SqlAgentContext(
                llm=llm,
                fast_llm=fast_llm or llm,
                retriever=retriever,
                query_executor=executor,
                max_retries=settings.max_sql_retries,
                max_rows=settings.sql_max_rows,
            )

            collected: dict[str, Any] = {
                "sub_query": sub_query,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "sql": "",
            }
            async for evt in sql_agent_graph.astream(
                input=sql_state, context=sql_ctx, stream_mode="custom"
            ):
                if not isinstance(evt, dict):
                    continue
                etype = evt.get("type")
                if etype == "step":
                    step_evt: dict[str, Any] = {
                        "type": "agent_step",
                        "agent": "sql_agent",
                        "sub_query": sub_query,
                        "step": evt.get("step"),
                        "status": evt.get("status"),
                    }
                    if evt.get("model_tier"):
                        step_evt["model_tier"] = evt["model_tier"]
                    if evt.get("intent"):
                        step_evt["intent"] = evt["intent"]
                    stream_writer(step_evt)
                elif etype == "sql":
                    collected["sql"] = evt.get("sql", "")
                    collected["explanation"] = evt.get("explanation", "")
                    stream_writer({**evt, "agent": "sql_agent", "sub_query": sub_query})
                elif etype == "result":
                    collected["columns"] = evt.get("columns", [])
                    collected["rows"] = evt.get("rows", [])
                    collected["row_count"] = evt.get("row_count", 0)
                    collected["truncated"] = evt.get("truncated", False)
                    collected["sql"] = evt.get("sql", collected["sql"])
                    stream_writer({**evt, "agent": "sql_agent", "sub_query": sub_query})
                elif etype in {"notice", "error"}:
                    if etype == "notice":
                        if evt.get("kind") != "embedding_degraded":
                            collected["notice"] = evt.get("message", "")
                        if evt.get("suggested_alternatives"):
                            collected["suggested_alternatives"] = list(
                                evt["suggested_alternatives"]
                            )
                        if evt.get("missing_concepts"):
                            collected["missing_concepts"] = list(
                                evt["missing_concepts"]
                            )
                        if evt.get("suggested_kbs"):
                            collected["suggested_kbs"] = list(evt["suggested_kbs"])
                        if evt.get("can_upload_data"):
                            collected["can_upload_data"] = True
                    else:
                        collected["error"] = evt.get("message", "")
                    stream_writer({**evt, "agent": "sql_agent", "sub_query": sub_query})
            return collected

    return _run_sub_query


async def supervisor_route(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Rewrite query, grade ambiguity, and choose Fast Path, Multi-Agent, or HITL clarify."""
    writer = runtime.stream_writer
    writer(
        {
            "type": "agent_step",
            "agent": "supervisor",
            "step": "意图识别与任务规划",
            "status": "running",
            "model_tier": "fast",
        }
    )

    query = state["query"].strip()
    kb_name = state.get("knowledge_base_name") or state["knowledge_base_id"]
    allow_clarification = state.get("allow_clarification", True)
    clarification_round = state.get("clarification_round", 0)
    max_rounds = state.get(
        "max_clarification_rounds", runtime.context.get("max_clarification_rounds", 2)
    )
    enabled_mcp = list(state.get("enabled_mcp_tools") or [])
    report_mode = bool(state.get("report_mode", False))
    autonomous_mode = bool(state.get("autonomous_mode", False))

    if autonomous_mode:
        rewritten = query or "全面自主探索并深度诊断当前知识库数据"
        writer(
            {
                "type": "agent_step",
                "agent": "supervisor",
                "step": "意图识别与任务规划",
                "status": "done",
                "intent": "autonomous_diagnosis",
                "ambiguity_level": "clear",
                "model_tier": "fast",
            }
        )
        return {
            "intent": "autonomous_diagnosis",
            "rewritten_query": rewritten,
            "ambiguity_level": "clear",
            "assumption_note": "",
            "sub_queries": [],
            "builtin_tool_calls": [],
            "use_mcp": False,
            "direct_reply": "",
        }

    llm = runtime.context.get("fast_llm") or runtime.context["llm"]
    try:
        response = await llm.ainvoke(
            [
                SystemMessage(content=SUPERVISOR_SYSTEM),
                HumanMessage(
                    content=build_supervisor_human(
                        query=query,
                        kb_name=kb_name,
                        catalog_summary=state.get("catalog_summary", ""),
                        history=list(state.get("conversation_history") or []),
                        enabled_mcp_tools=enabled_mcp,
                        allow_clarification=allow_clarification,
                        clarification_round=clarification_round,
                        report_mode=report_mode,
                    )
                ),
            ]
        )
        decision = SupervisorDecision.model_validate(
            _parse_json_object(_extract_text(response.content))
        )
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("supervisor_route_fallback", error=str(exc))
        decision = SupervisorDecision(
            intent="report_generation" if report_mode else "data_query",
            rewritten_query=query,
            ambiguity_level="clear",
            sub_queries=[query],
        )

    intent = decision.intent
    rewritten = decision.rewritten_query.strip() or query
    assumption_note = decision.assumption_note.strip()

    if report_mode and intent not in {"chitchat", "tool_only"}:
        intent = "report_generation"

    # Enforce hard cap on clarification rounds or headless mode (e.g., MCP Server calls)
    if intent == "clarify" and (not allow_clarification or clarification_round >= max_rounds):
        intent = "data_analysis"
        if not assumption_note:
            assumption_note = "已达到追问上限，默认按全渠道整体成交总额(GMV)与可用周期进行分析。"

    if intent == "mcp_only" and not enabled_mcp:
        intent = "data_query"

    sub_queries = [q.strip() for q in decision.sub_queries if q.strip()][:3]
    if intent in {"data_query", "data_analysis"} and not sub_queries:
        sub_queries = [rewritten]

    builtin_calls = [
        {
            "name": str(item.get("name", "")).strip(),
            "args": item.get("args") if isinstance(item.get("args"), dict) else {},
        }
        for item in decision.builtin_tool_calls[:4]
        if isinstance(item, dict) and str(item.get("name", "")).strip()
    ]
    if intent == "tool_only" and not builtin_calls:
        builtin_calls = [{"name": "get_current_time", "args": {}}]

    writer(
        {
            "type": "agent_step",
            "agent": "supervisor",
            "step": "意图识别与任务规划",
            "status": "done",
            "intent": intent,
            "ambiguity_level": decision.ambiguity_level,
            "model_tier": "fast",
        }
    )

    return {
        "intent": intent,
        "rewritten_query": rewritten,
        "ambiguity_level": decision.ambiguity_level,
        "assumption_note": assumption_note,
        "clarification_question": decision.clarification_question.strip(),
        "clarification_options": decision.clarification_options[:4],
        "sub_queries": sub_queries,
        "builtin_tool_calls": builtin_calls,
        "use_mcp": bool(decision.use_mcp and enabled_mcp),
        "direct_reply": decision.direct_reply.strip(),
        "max_clarification_rounds": max_rounds,
    }


async def clarify_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Pause graph via LangGraph interrupt() so the user can disambiguate via UI options."""
    next_round = state.get("clarification_round", 0) + 1
    question = state.get("clarification_question") or "请进一步明确您想分析的业务指标或维度范围："
    options = list(state.get("clarification_options") or [])

    user_reply = interrupt(
        {
            "question": question,
            "options": options,
            "round": next_round,
        }
    )
    reply_text = str(user_reply).strip()
    updated_query = f"{state['query']}（补充确认：{reply_text}）" if reply_text else state["query"]
    history = list(state.get("conversation_history") or [])
    history.append({"role": "assistant", "content": question})
    history.append({"role": "user", "content": reply_text})

    return {
        "query": updated_query,
        "conversation_history": history,
        "clarification_round": next_round,
    }


async def direct_reply_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Emit immediate response for chitchat or schema meta-inquiries."""
    reply = state.get("direct_reply") or "您好，我可以帮您查询并分析当前知识库中的业务数据。"
    runtime.stream_writer(
        {
            "type": "answer",
            "message": reply,
            "follow_up_suggestions": [],
        }
    )
    return {"final_answer": reply, "follow_up_suggestions": []}


def _format_builtin_tool_answer(traces: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in traces:
        name = item["name"]
        try:
            data = json.loads(item["result"])
        except Exception:
            data = {}
        if item["is_error"] or not isinstance(data, dict) or data.get("error"):
            err = data.get("error") if isinstance(data, dict) else item["result"]
            lines.append(f"- `{name}` 调用失败：{err}")
            continue
        if name == "get_current_time":
            lines.append(
                f"当前时间：**{data.get('date')} {data.get('time')}**"
                f"（{data.get('weekday')}，时区 `{data.get('timezone')}`）"
            )
        elif name == "resolve_relative_date_range":
            lines.append(
                f"- **{data.get('expression')}**（参考日期 {data.get('reference_date')}）："
                f"`{data.get('start_date')}` 至 `{data.get('end_date')}`（共 {data.get('days')} 天）"
            )
        else:
            lines.append(f"- `{name}`：{json.dumps(data, ensure_ascii=False)}")
    return "\n\n".join(lines) if lines else "内置工具执行完成。"


async def builtin_tool_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Execute built-in local tools (e.g. current time, relative date ranges) and reply."""
    writer = runtime.stream_writer
    step = "调用内置时间工具"
    writer(
        {
            "type": "agent_step",
            "agent": "builtin_tool",
            "step": step,
            "status": "running",
        }
    )

    calls = list(state.get("builtin_tool_calls") or [])
    if not calls:
        calls = [{"name": "get_current_time", "args": {}}]

    traces: list[dict[str, Any]] = []
    for call in calls[:4]:
        name = str(call.get("name") or "get_current_time")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        writer({"type": "tool_call", "agent": "builtin_tool", "name": name, "args": args})
        output, is_err = execute_builtin_tool(name, args)
        writer(
            {
                "type": "tool_result",
                "agent": "builtin_tool",
                "name": name,
                "result": output,
                "is_error": is_err,
            }
        )
        traces.append({"name": name, "args": args, "result": output, "is_error": is_err})

    answer = _format_builtin_tool_answer(traces)
    writer(
        {
            "type": "agent_step",
            "agent": "builtin_tool",
            "step": step,
            "status": "done",
        }
    )
    writer(
        {
            "type": "answer",
            "message": answer,
            "follow_up_suggestions": [],
        }
    )
    return {"final_answer": answer, "follow_up_suggestions": []}


def _format_fast_value(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{int(value):,}" if value.is_integer() else f"{value:,.2f}"
    return str(value)


def _has_meaningful_rows(rows: Any) -> bool:
    """Return False when rows are empty or represent a single all-NULL aggregate row."""
    if not rows:
        return False
    if (
        len(rows) == 1
        and isinstance(rows[0], dict)
        and rows[0]
        and all(v is None for v in rows[0].values())
    ):
        return False
    return True


def _format_fast_rows_markdown(columns: list[str], rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    cols = columns or list(rows[0].keys())
    if not cols:
        return ""
    if len(rows) == 1:
        row = rows[0]
        return "\n".join(f"- **{col}**：{_format_fast_value(row.get(col))}" for col in cols)
    if len(rows) <= 5:
        header = "| " + " | ".join(cols) + " |"
        sep = "| " + " | ".join("---" for _ in cols) + " |"
        body = [
            "| " + " | ".join(_format_fast_value(row.get(col)) for col in cols) + " |"
            for row in rows
        ]
        return "\n".join([header, sep, *body])
    return ""


async def _try_mcp_fallback(
    *,
    query: str,
    missing_reason: str,
    missing_concepts: list[str],
    state: OrchestratorState,
    runtime: Runtime[OrchestratorContext],
) -> dict[str, Any] | None:
    """Run a fast relevance gate and safely fall back to external MCP tools when DB lacks data."""
    mcp_cfgs = _resolve_runtime_mcp_configs(state, runtime)
    if not mcp_cfgs:
        return None

    writer = runtime.stream_writer
    fast_llm = runtime.context.get("fast_llm") or runtime.context["llm"]
    mcp_client = runtime.context["mcp_client"]
    state_enabled = set(state.get("enabled_mcp_tools") or [])

    gate_step = "评估外部 MCP 工具兜底"
    writer(
        {
            "type": "agent_step",
            "agent": "mcp_agent",
            "step": gate_step,
            "status": "running",
            "model_tier": "fast",
        }
    )
    active_tools: list[dict[str, str]] = []
    for cfg in mcp_cfgs:
        allowed = set(cfg.enabled_tools)
        if state_enabled:
            allowed &= state_enabled
        if not allowed:
            continue
        try:
            all_tools = await mcp_client.list_tools(cfg)
        except Exception as exc:
            logger.warning("mcp_fallback_list_failed", server=cfg.name or cfg.url, error=str(exc))
            continue
        for t in all_tools:
            if t.name in allowed:
                active_tools.append(
                    {
                        "name": t.name,
                        "description": f"[{cfg.name}] {t.description}"
                        if cfg.name and len(mcp_cfgs) > 1
                        else t.description,
                    }
                )

    if not active_tools:
        writer(
            {
                "type": "agent_step",
                "agent": "mcp_agent",
                "step": gate_step,
                "status": "done",
                "model_tier": "fast",
            }
        )
        return None

    try:
        gate_resp = await fast_llm.ainvoke(
            [
                SystemMessage(content=MCP_FALLBACK_GATE_SYSTEM),
                HumanMessage(
                    content=build_mcp_fallback_gate_human(
                        query=query,
                        missing_reason=missing_reason,
                        missing_concepts=missing_concepts,
                        tools=active_tools,
                    )
                ),
            ]
        )
        gate = McpFallbackGateOutput.model_validate(
            _parse_json_object(_extract_text(gate_resp.content))
        )
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("mcp_fallback_gate_failed", error=str(exc))
        gate = McpFallbackGateOutput(can_answer=False, reason=str(exc))

    writer(
        {
            "type": "agent_step",
            "agent": "mcp_agent",
            "step": gate_step,
            "status": "done",
            "model_tier": "fast",
        }
    )
    if not gate.can_answer:
        return None

    return await run_mcp_react_agent(
        query,
        mcp_cfgs,
        fast_llm,
        mcp_client,
        stream_writer=writer,
    )


def _has_usable_mcp_result(mcp_result: dict[str, Any] | None) -> bool:
    if not mcp_result or mcp_result.get("error"):
        return False
    if str(mcp_result.get("summary") or "").strip():
        return True
    traces = mcp_result.get("tool_trace") or []
    return any(not t.get("is_error") for t in traces if isinstance(t, dict))


async def fast_sql_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Fast Path: execute a single SQL Agent query and optionally attach a deterministic chart."""
    writer = runtime.stream_writer
    sql_runner = runtime.context["sql_runner"]
    query = state.get("rewritten_query") or state["query"]

    res = await sql_runner(query, state, writer)
    results = [res]

    if res.get("notice") and not _has_meaningful_rows(res.get("rows")):
        mcp_result = await _try_mcp_fallback(
            query=query,
            missing_reason=str(res.get("notice") or ""),
            missing_concepts=list(res.get("missing_concepts") or []),
            state=state,
            runtime=runtime,
        )
        if _has_usable_mcp_result(mcp_result):
            assert mcp_result is not None
            writer(
                {
                    "type": "agent_step",
                    "agent": "synthesizer",
                    "step": "汇总结论与核验数字",
                    "status": "running",
                    "model_tier": "strong",
                }
            )
            strong_llm = runtime.context["llm"]
            try:
                synth_resp = await strong_llm.ainvoke(
                    [
                        SystemMessage(content=SYNTHESIZER_SYSTEM),
                        HumanMessage(
                            content=build_synthesizer_human(
                                query=query,
                                assumption_note=state.get("assumption_note", ""),
                                sql_results=results,
                                analytics_summary={},
                                mcp_result=mcp_result,
                            )
                        ),
                    ]
                )
                parsed_synth = SynthesizerOutput.model_validate(
                    _parse_json_object(_extract_text(synth_resp.content))
                )
                synth_body = parsed_synth.answer_markdown.strip()
                suggestions = parsed_synth.follow_up_suggestions[:3]
            except Exception as exc:
                reraise_if_fatal_llm_error(exc)
                logger.warning("mcp_fallback_synth_fallback", error=str(exc))
                synth_body = str(mcp_result.get("summary") or "外部 MCP 工具已完成补充查询。")
                suggestions = list(res.get("suggested_alternatives") or [])[:3]

            answer = (
                "> 数据来源说明：当前数仓缺少相关字段，以下结论由外部 MCP 工具补充获取。\n\n"
                f"{synth_body}"
            )
            writer(
                {
                    "type": "agent_step",
                    "agent": "synthesizer",
                    "step": "汇总结论与核验数字",
                    "status": "done",
                    "model_tier": "strong",
                }
            )
            writer(
                {
                    "type": "answer",
                    "message": answer,
                    "follow_up_suggestions": suggestions,
                }
            )
            return {
                "sql_results": results,
                "mcp_result": mcp_result,
                "final_answer": answer,
                "follow_up_suggestions": suggestions,
            }

    if res.get("error") or (res.get("notice") and not _has_meaningful_rows(res.get("rows"))):
        return {
            "sql_results": results,
            "follow_up_suggestions": list(res.get("suggested_alternatives") or []),
        }

    rows = res.get("rows") or []
    analysis_out: dict[str, Any] = {}
    raw_query = state.get("query", "")
    hint_query = query if not raw_query or raw_query == query else f"{raw_query} {query}"
    custom_req = detect_custom_chart_request(str(res.get("explanation") or ""), hint_query)
    if len(rows) >= 2 or (len(rows) == 1 and custom_req and custom_req[0] == "gauge"):
        chart_llm = runtime.context.get("fast_llm") or runtime.context.get("llm")
        analysis_out = await run_analysis_and_viz_async(
            query, results, raw_query=raw_query, llm=chart_llm, stream_writer=writer
        )

    parts: list[str] = []
    if state.get("assumption_note"):
        parts.append(f"> 口径说明：{state['assumption_note']}")
    if res.get("explanation"):
        parts.append(str(res["explanation"]))
    data_markdown = _format_fast_rows_markdown(list(res.get("columns") or []), rows)
    if data_markdown:
        parts.append(data_markdown)
    parts.append(f"共返回 **{len(rows)}** 行数据。")
    answer = "\n\n".join(parts)

    suggestions = list(res.get("suggested_alternatives") or [])
    writer(
        {
            "type": "answer",
            "message": answer,
            "follow_up_suggestions": suggestions,
        }
    )
    return {
        "sql_results": results,
        "analytics_summary": analysis_out.get("analytics_summary", {}),
        "chart_spec": analysis_out.get("chart_spec", {}),
        "final_answer": answer,
        "follow_up_suggestions": suggestions,
    }


async def run_specialists_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Fan out concurrently to SQL Agent sub-queries and optional MCP ReAct Agent."""
    writer = runtime.stream_writer
    sql_runner = runtime.context["sql_runner"]
    llm = runtime.context.get("fast_llm") or runtime.context["llm"]
    mcp_client = runtime.context["mcp_client"]

    intent = state.get("intent", "data_analysis")
    sub_queries = list(state.get("sub_queries") or [])
    tasks: list[Awaitable[Any]] = []

    run_sql = intent != "mcp_only"
    if run_sql:
        if not sub_queries:
            sub_queries = [state.get("rewritten_query") or state["query"]]
        for sq in sub_queries[:3]:
            tasks.append(sql_runner(sq, state, writer))

    mcp_cfgs = _resolve_runtime_mcp_configs(state, runtime)
    run_mcp = (intent == "mcp_only" or state.get("use_mcp", False)) and bool(mcp_cfgs)
    if run_mcp:
        tasks.append(
            run_mcp_react_agent(
                state.get("rewritten_query") or state["query"],
                mcp_cfgs,
                llm,
                mcp_client,
                stream_writer=writer,
            )
        )

    outcomes = await asyncio.gather(*tasks, return_exceptions=True)

    sql_count = len(sub_queries[:3]) if run_sql else 0
    sql_results: list[dict[str, Any]] = []
    for idx in range(sql_count):
        out = outcomes[idx]
        if isinstance(out, Exception):
            sql_results.append({"sub_query": sub_queries[idx], "error": str(out)})
        else:
            sql_results.append(out)

    mcp_result: dict[str, Any] = {}
    if run_mcp:
        mcp_out = outcomes[-1]
        if isinstance(mcp_out, Exception):
            mcp_result = {"error": str(mcp_out)}
        else:
            mcp_result = mcp_out
    elif (
        run_sql
        and not any(r.get("rows") for r in sql_results)
        and any(r.get("notice") for r in sql_results)
    ):
        merged_reasons = "；".join(
            str(r["notice"]) for r in sql_results if r.get("notice")
        )
        merged_concepts = list(
            dict.fromkeys(
                c
                for r in sql_results
                for c in (r.get("missing_concepts") or [])
                if c
            )
        )
        fallback_mcp = await _try_mcp_fallback(
            query=state.get("rewritten_query") or state["query"],
            missing_reason=merged_reasons,
            missing_concepts=merged_concepts,
            state=state,
            runtime=runtime,
        )
        if fallback_mcp is not None:
            mcp_result = fallback_mcp

    return {"sql_results": sql_results, "mcp_result": mcp_result}


async def analyze_and_viz_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Run deterministic statistical & ECharts analysis over collected SQL results."""
    sql_results = list(state.get("sql_results") or [])
    if not sql_results:
        return {"analytics_summary": {}, "chart_spec": {}}
    query = state.get("rewritten_query") or state["query"]
    raw_query = state.get("query", "")
    chart_llm = runtime.context.get("fast_llm") or runtime.context.get("llm")
    return await run_analysis_and_viz_async(
        query, sql_results, raw_query=raw_query, llm=chart_llm, stream_writer=runtime.stream_writer
    )


async def synthesize_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Synthesize grounded business insights and follow-up suggestions."""
    writer = runtime.stream_writer
    writer(
        {
            "type": "agent_step",
            "agent": "synthesizer",
            "step": "汇总结论与核验数字",
            "status": "running",
            "model_tier": "strong",
        }
    )

    llm = runtime.context["llm"]
    query = state.get("rewritten_query") or state["query"]
    sql_results = list(state.get("sql_results") or [])
    analytics_summary = dict(state.get("analytics_summary") or {})
    mcp_result = dict(state.get("mcp_result") or {})
    assumption_note = state.get("assumption_note", "")

    synth_human = build_synthesizer_human(
        query=query,
        assumption_note=assumption_note,
        sql_results=sql_results,
        analytics_summary=analytics_summary,
        mcp_result=mcp_result,
    )
    try:
        parsed_result: SynthesizerOutput | None = None
        last_raw_text = ""
        last_parse_err: Exception | None = None
        for attempt in range(2):
            if attempt == 0:
                messages = [
                    SystemMessage(content=SYNTHESIZER_SYSTEM),
                    HumanMessage(content=synth_human),
                ]
            else:
                logger.warning("synthesizer_json_retry", error=str(last_parse_err))
                messages = [
                    SystemMessage(content=SYNTHESIZER_SYSTEM),
                    HumanMessage(content=synth_human),
                    AIMessage(content=last_raw_text[:6000]),
                    HumanMessage(
                        content=(
                            f"你刚才输出的 JSON 解析或校验失败：{last_parse_err}。"
                            "请严格修复为合法的 RFC 8259 纯 JSON 对象："
                            "不要包含多余尾逗号、字符串内的双引号必须转义、不要输出 Markdown 或额外解释。"
                        )
                    ),
                ]
            if attempt == 0 and callable(getattr(llm, "astream", None)):
                raw_parts: list[str] = []
                extractor = _JsonFieldStreamExtractor("answer_markdown")
                streamed_any = False
                try:
                    async for chunk in llm.astream(messages):
                        piece = _extract_chunk_text(
                            chunk.content if hasattr(chunk, "content") else chunk
                        )
                        if not piece:
                            continue
                        raw_parts.append(piece)
                        delta = extractor.feed(piece)
                        if delta:
                            streamed_any = True
                            writer({"type": "answer_delta", "delta": delta})
                    last_raw_text = "".join(raw_parts).strip()
                except (NotImplementedError, TypeError):
                    if streamed_any:
                        raise
                    response = await llm.ainvoke(messages)
                    last_raw_text = _extract_text(response.content)
            else:
                response = await llm.ainvoke(messages)
                last_raw_text = _extract_text(response.content)
            try:
                parsed_result = SynthesizerOutput.model_validate(
                    _parse_json_object(last_raw_text)
                )
                break
            except (json.JSONDecodeError, ValueError) as parse_exc:
                last_parse_err = parse_exc
                if attempt == 1:
                    raise
        assert parsed_result is not None
        answer = parsed_result.answer_markdown.strip()
        suggestions = parsed_result.follow_up_suggestions[:3]
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("synthesizer_fallback", error=str(exc))
        answer = (
            json.dumps(analytics_summary, ensure_ascii=False, indent=2)
            if analytics_summary
            else mcp_result.get("summary", "分析已完成。")
        )
        suggestions = []

    writer(
        {
            "type": "agent_step",
            "agent": "synthesizer",
            "step": "汇总结论与核验数字",
            "status": "done",
            "model_tier": "strong",
        }
    )
    writer(
        {
            "type": "answer",
            "message": answer,
            "follow_up_suggestions": suggestions,
        }
    )
    return {
        "final_answer": answer,
        "follow_up_suggestions": suggestions,
    }


async def report_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Generate a multi-card executive report dashboard with parallel SQL & deterministic viz."""
    return await run_report_pipeline(state, runtime)


async def autonomous_node(
    state: OrchestratorState, runtime: Runtime[OrchestratorContext]
) -> dict[str, Any]:
    """Run autonomous multi-stage data exploration, hypothesis testing, and diagnosis."""
    return await run_autonomous_diagnosis(state, runtime)


def _route_after_supervisor(state: OrchestratorState) -> str:
    intent = state.get("intent", "data_query")
    if intent == "clarify":
        return "clarify_node"
    if intent in {"chitchat", "meta_inquiry"}:
        return "direct_reply_node"
    if intent == "tool_only":
        return "builtin_tool_node"
    if intent == "autonomous_diagnosis":
        return "autonomous_node"
    if intent == "report_generation":
        return "report_node"
    if intent == "data_query":
        return "fast_sql_node"
    return "run_specialists_node"


def build_orchestrator_graph(checkpointer: BaseCheckpointSaver[Any] | None = None):
    """Compile and return the Multi-Agent Orchestrator StateGraph."""
    builder = StateGraph(
        state_schema=OrchestratorState,
        context_schema=OrchestratorContext,
    )
    builder.add_node("supervisor_route", supervisor_route)
    builder.add_node("clarify_node", clarify_node)
    builder.add_node("direct_reply_node", direct_reply_node)
    builder.add_node("builtin_tool_node", builtin_tool_node)
    builder.add_node("fast_sql_node", fast_sql_node)
    builder.add_node("report_node", report_node)
    builder.add_node("autonomous_node", autonomous_node)
    builder.add_node("run_specialists_node", run_specialists_node)
    builder.add_node("analyze_and_viz_node", analyze_and_viz_node)
    builder.add_node("synthesize_node", synthesize_node)

    builder.add_edge(START, "supervisor_route")
    builder.add_conditional_edges(
        "supervisor_route",
        _route_after_supervisor,
        {
            "clarify_node": "clarify_node",
            "direct_reply_node": "direct_reply_node",
            "builtin_tool_node": "builtin_tool_node",
            "fast_sql_node": "fast_sql_node",
            "report_node": "report_node",
            "autonomous_node": "autonomous_node",
            "run_specialists_node": "run_specialists_node",
        },
    )
    builder.add_edge("clarify_node", "supervisor_route")
    builder.add_edge("direct_reply_node", END)
    builder.add_edge("builtin_tool_node", END)
    builder.add_edge("fast_sql_node", END)
    builder.add_edge("report_node", END)
    builder.add_edge("autonomous_node", END)
    builder.add_edge("run_specialists_node", "analyze_and_viz_node")
    builder.add_edge("analyze_and_viz_node", "synthesize_node")
    builder.add_edge("synthesize_node", END)

    return builder.compile(checkpointer=checkpointer)
