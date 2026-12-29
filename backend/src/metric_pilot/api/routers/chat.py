"""SSE streaming Multi-Agent chat endpoint with HITL clarification resume and session history."""

import hashlib
import json
import secrets
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    SqlRunnerFn,
)
from metric_pilot.agents.orchestrator_prompts import format_user_preferences_prompt
from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_fast_llm,
    get_llm,
    get_mcp_client,
    get_metadata_repository,
    get_orchestrator_graph,
    get_sql_runner,
)
from metric_pilot.api.routers.mcp import resolve_user_mcp_configs
from metric_pilot.api.schemas import ChatRequest, SessionSummary
from metric_pilot.cache.query_cache import compute_policy_fingerprint, query_cache
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    LlmFatalApiError,
    classify_llm_api_error,
    format_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import QueryAuditLogModel, SessionShareModel, UserModel
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.mcp.client import McpClientManager
from metric_pilot.observability.metrics import (
    TokenUsageTracker,
    current_usage_tracker,
    metrics_registry,
)
from metric_pilot.observability.tracing import current_trace_id, traced_span
from metric_pilot.reports.exporters import build_session_docx, build_session_markdown
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.data_policy import load_user_kb_policies

logger = get_logger(__name__)

chat_router = APIRouter(prefix="/api", tags=["chat"])


def _sse_frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _extract_tables_from_sqls(sql_list: list[Any], dialect: str) -> list[str]:
    """Extract unique referenced table names from executed SQL entries via sqlglot."""
    try:
        from sqlglot import exp
        from sqlglot import parse as sqlglot_parse
    except Exception:
        return []
    read_d = "tsql" if dialect == "mssql" else ("mysql" if dialect in {"starrocks", "doris"} else dialect)
    tables: list[str] = []
    seen: set[str] = set()
    for item in sql_list:
        sql_text = str(item.get("sql") if isinstance(item, dict) else item or "").strip()
        if not sql_text:
            continue
        try:
            stmts = sqlglot_parse(sql_text, read=read_d)
        except Exception:
            continue
        for stmt in stmts:
            if stmt is None:
                continue
            cte_names = {
                cte.alias_or_name.lower()
                for cte in stmt.find_all(exp.CTE)
                if cte.alias_or_name
            }
            for tbl in stmt.find_all(exp.Table):
                name = (tbl.name or "").strip()
                if not name or name.lower() in cte_names or name.lower() in seen:
                    continue
                seen.add(name.lower())
                tables.append(name)
    return tables


@chat_router.post("/chat")
async def chat_stream(
    body: ChatRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    orchestrator_graph: Annotated[Any, Depends(get_orchestrator_graph)],
    sql_runner: Annotated[SqlRunnerFn, Depends(get_sql_runner)],
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    llm: Annotated[BaseChatModel, Depends(get_llm)],
    fast_llm: Annotated[BaseChatModel, Depends(get_fast_llm)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> StreamingResponse:
    """Stream Multi-Agent steps, HITL clarifications, SQL, charts, and answers via SSE."""

    async def event_generator():
        started = time.perf_counter()
        session_id = body.session_id or uuid.uuid4().hex
        assistant_payload: dict[str, Any] = {"sqls": [], "results": [], "tool_calls": []}
        assistant_summary = ""
        assistant_message_id: str | None = None
        tracker = TokenUsageTracker()
        usage_ctx_token = current_usage_tracker.set(tracker)
        metrics_registry.inc_active_streams()
        cache_hit = False
        cache_eligible = False
        policy_fp = "default"
        cache_kb_id = body.knowledge_base_id
        span_stack = ExitStack()
        span_stack.enter_context(
            traced_span(
                "chat.stream",
                attributes={
                    "mp.agent": "api",
                    "mp.user": current_user.username,
                    "mp.kb_id": body.knowledge_base_id,
                    "mp.mode": body.mode,
                    "mp.query": (body.query or body.resume_input or "")[:200],
                },
            )
        )
        active_trace_id = current_trace_id()
        if active_trace_id:
            assistant_payload["trace_id"] = active_trace_id

        try:
            # Daily token quota check & user analysis preferences (gracefully skipped on minimal test DB mocks)
            user_preferences_text = ""
            try:
                async with db_manager.session() as quota_session:
                    user_row = await quota_session.get(UserModel, current_user.id)
                    if user_row is not None:
                        user_preferences_text = format_user_preferences_prompt(
                            getattr(user_row, "preferences_json", None)
                        )
                    user_quota = (
                        getattr(user_row, "daily_token_quota", None) if user_row is not None else None
                    )
                    effective_quota = (
                        int(user_quota)
                        if user_quota is not None
                        else int(getattr(settings, "default_daily_token_quota", 0) or 0)
                    )
                    if effective_quota > 0:
                        today_start = datetime.now(timezone.utc).replace(
                            hour=0, minute=0, second=0, microsecond=0
                        )
                        used_tokens = int(
                            await quota_session.scalar(
                                select(func.coalesce(func.sum(QueryAuditLogModel.total_tokens), 0))
                                .where(
                                    QueryAuditLogModel.user_id == current_user.id,
                                    QueryAuditLogModel.created_at >= today_start,
                                )
                            )
                            or 0
                        )
                        if used_tokens >= effective_quota:
                            metrics_registry.record_quota_rejection()
                            quota_msg = (
                                f"今日 Token 配额已用尽（已用 {used_tokens:,} / 限额 {effective_quota:,}），"
                                "请明日再试或联系管理员调整配额。"
                            )
                            yield _sse_frame({"type": "error", "message": quota_msg})
                            yield _sse_frame(
                                {
                                    "type": "done",
                                    "session_id": session_id,
                                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                                    "usage": tracker.to_dict(),
                                }
                            )
                            return
            except Exception as quota_exc:
                logger.debug("quota_check_skipped", error=str(quota_exc))

            scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
            if scope is not None and not can_access_kb(
                scope,
                current_user.id,
                current_user.is_admin,
                user_department_ids=current_user.department_ids,
            ):
                yield _sse_frame({"type": "error", "message": "无权访问该私有知识库"})
                yield _sse_frame(
                    {
                        "type": "done",
                        "session_id": session_id,
                        "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    }
                )
                return

            catalog = await repo.get_knowledge_base_catalog(body.knowledge_base_id)
            if catalog is None:
                yield _sse_frame({"type": "error", "message": "所选知识库不存在"})
                yield _sse_frame(
                    {
                        "type": "done",
                        "session_id": session_id,
                        "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    }
                )
                return

            default_autonomous_query = f"对「{catalog['name']}」进行 AI 自主经营体检与深度诊断"
            user_text = (
                body.resume_input.strip()
                if body.resume_input and body.resume_input.strip()
                else (body.query.strip() or default_autonomous_query)
            )
            recent_history: list[dict[str, str]] = []
            try:
                session_id = await repo.ensure_session(
                    session_id,
                    body.knowledge_base_id,
                    title=user_text,
                    owner_id=current_user.id,
                )
                if body.session_id:
                    recent_history = await repo.get_recent_messages(session_id, limit=8)
                await repo.append_message(session_id, "user", user_text)
            except PermissionError as perm_exc:
                yield _sse_frame({"type": "error", "message": str(perm_exc)})
                yield _sse_frame(
                    {
                        "type": "done",
                        "session_id": session_id,
                        "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    }
                )
                return
            except Exception as persist_exc:
                logger.warning("session_persist_skipped", error=str(persist_exc))

            resolved_mcp_configs = []
            if body.mcp_server_ids:
                resolved_mcp_configs = await resolve_user_mcp_configs(
                    db_manager,
                    settings,
                    current_user,
                    body.mcp_server_ids,
                    tool_overrides=body.mcp_tool_overrides or None,
                )
            if body.mcp_server and body.mcp_server.enabled_tools:
                resolved_mcp_configs.append(body.mcp_server)

            rls_rules: list[Any] = []
            mask_rules: list[Any] = []
            lineage_meta: dict[str, Any] | None = None
            kb_scope = None
            try:
                kb_scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
                async with db_manager.session() as pol_session:
                    rls_rules, mask_rules = await load_user_kb_policies(
                        pol_session,
                        catalog["id"],
                        user_id=current_user.id,
                        is_admin=current_user.is_admin,
                        user_department_ids=current_user.department_ids,
                    )
            except Exception:
                rls_rules, mask_rules = [], []

            cache_kb_id = catalog["id"]
            cache_eligible = (
                int(getattr(settings, "query_cache_ttl_seconds", 0) or 0) > 0
                and not body.bypass_cache
                and not (body.resume_input and body.resume_input.strip())
                and body.mode == "auto"
                and not resolved_mcp_configs
                and len(recent_history) == 0
                and bool(body.query.strip())
            )
            if cache_eligible:
                policy_fp = compute_policy_fingerprint(rls_rules, mask_rules)
                if user_preferences_text:
                    pref_hash = hashlib.sha256(user_preferences_text.encode("utf-8")).hexdigest()[:12]
                    policy_fp = f"{policy_fp}:pref_{pref_hash}"

                cached = query_cache.get(cache_kb_id, body.mode, body.query, policy_fp)
                if cached is not None:
                    cache_hit = True
                    metrics_registry.record_cache_hit()
                    yield _sse_frame(
                        {
                            "type": "step",
                            "agent": "cache",
                            "status": "done",
                            "title": "命中热点查询缓存（0 Token 秒回）",
                        }
                    )
                    for sql_item in cached.get("sqls") or []:
                        if isinstance(sql_item, dict):
                            yield _sse_frame({"type": "sql", **sql_item})
                        else:
                            yield _sse_frame({"type": "sql", "sql": str(sql_item)})
                    for res_item in cached.get("results") or []:
                        yield _sse_frame({"type": "result", **res_item})
                    if cached.get("chart"):
                        yield _sse_frame({"type": "chart", **cached["chart"]})
                    assistant_summary = str(cached.get("answer") or "")
                    assistant_payload["sqls"] = list(cached.get("sqls") or [])
                    assistant_payload["results"] = list(cached.get("results") or [])
                    if cached.get("chart"):
                        assistant_payload["chart"] = dict(cached["chart"])
                    if cached.get("lineage"):
                        lineage_meta = dict(cached["lineage"])
                        assistant_payload["lineage"] = lineage_meta
                    assistant_payload["cache_hit"] = True
                    assistant_payload["elapsed_ms"] = max(
                        1, int((time.perf_counter() - started) * 1000)
                    )
                    yield _sse_frame({"type": "answer", "message": assistant_summary})
                    if session_id and assistant_summary:
                        try:
                            assistant_message_id = await repo.append_message(
                                session_id,
                                "assistant",
                                assistant_summary,
                                payload=assistant_payload,
                            )
                        except Exception as persist_exc:
                            logger.warning("cache_message_persist_skipped", error=str(persist_exc))
                else:
                    metrics_registry.record_cache_miss()

            if not cache_hit:
                config = {"configurable": {"thread_id": session_id}}
                ctx = OrchestratorContext(
                    llm=llm,
                    fast_llm=fast_llm,
                    sql_runner=sql_runner,
                    mcp_client=mcp_client,
                    mcp_configs=resolved_mcp_configs,
                    max_clarification_rounds=2,
                )

                if body.resume_input and body.resume_input.strip():
                    graph_input: Any = Command(resume=body.resume_input.strip())
                else:
                    enabled_tools: list[str] = []
                    seen_tool_names: set[str] = set()
                    for cfg in resolved_mcp_configs:
                        for tname in cfg.enabled_tools:
                            if tname not in seen_tool_names:
                                seen_tool_names.add(tname)
                                enabled_tools.append(tname)
                    graph_input = OrchestratorState(
                        query=body.query.strip(),
                        knowledge_base_id=catalog["id"],
                        knowledge_base_name=catalog["name"],
                        catalog_summary=json.dumps(catalog, ensure_ascii=False, default=str),
                        conversation_history=recent_history,
                        user_id=current_user.id,
                        is_admin=current_user.is_admin,
                        user_department_ids=list(current_user.department_ids),
                        user_preferences=user_preferences_text,
                        mcp_config=None,
                        enabled_mcp_tools=enabled_tools,
                        allow_clarification=True,
                        clarification_round=0,
                        max_clarification_rounds=2,
                        report_mode=(body.mode == "report"),
                        autonomous_mode=(body.mode == "autonomous"),
                    )

                async for chunk in orchestrator_graph.astream(
                    input=graph_input,
                    config=config,
                    context=ctx,
                    stream_mode="custom",
                ):
                    if not isinstance(chunk, dict):
                        continue
                    etype = chunk.get("type")
                    if etype == "sql" and chunk.get("sql"):
                        assistant_payload["sqls"].append(chunk.get("sql"))
                    elif etype == "result":
                        rows_data = chunk.get("rows") or []
                        assistant_payload["row_count"] = chunk.get("row_count", len(rows_data))
                        assistant_payload["columns"] = chunk.get("columns") or []
                        assistant_payload["results"].append(
                            {
                                "columns": chunk.get("columns") or [],
                                "rows": rows_data[:200],
                                "row_count": chunk.get("row_count", len(rows_data)),
                                "truncated": bool(chunk.get("truncated", False)),
                                "row_limit": chunk.get("row_limit"),
                                "sql": chunk.get("sql", ""),
                                "sub_query": chunk.get("sub_query"),
                            }
                        )
                    elif etype == "chart":
                        chart_entry: dict[str, Any] = {
                            "chart_type": chunk.get("chart_type"),
                            "title": chunk.get("title"),
                            "option": chunk.get("option"),
                        }
                        if chunk.get("note"):
                            chart_entry["note"] = str(chunk.get("note"))
                        if chunk.get("is_dynamic"):
                            chart_entry["is_dynamic"] = True
                        assistant_payload["chart"] = chart_entry
                    elif etype == "tool_call":
                        assistant_payload["tool_calls"].append(
                            {
                                "agent": chunk.get("agent"),
                                "name": chunk.get("name"),
                                "args": chunk.get("args"),
                            }
                        )
                    elif etype == "tool_result":
                        matched = False
                        for trace in reversed(assistant_payload["tool_calls"]):
                            if trace.get("name") == chunk.get("name") and "result" not in trace:
                                trace["result"] = chunk.get("result")
                                trace["is_error"] = bool(chunk.get("is_error", False))
                                matched = True
                                break
                        if not matched:
                            assistant_payload["tool_calls"].append(
                                {
                                    "agent": chunk.get("agent"),
                                    "name": chunk.get("name"),
                                    "result": chunk.get("result"),
                                    "is_error": bool(chunk.get("is_error", False)),
                                }
                            )
                    elif etype == "python_code":
                        runs = list(assistant_payload.get("python_runs") or [])
                        runs.append(
                            {
                                "code": str(chunk.get("code") or ""),
                                "explanation": str(chunk.get("explanation") or ""),
                                "stdout": str(chunk.get("stdout") or "")[:4000],
                                "summary": chunk.get("summary") or {},
                                "elapsed_ms": int(chunk.get("elapsed_ms") or 0),
                                "status": str(chunk.get("status") or "ok"),
                                "error": chunk.get("error"),
                            }
                        )
                        assistant_payload["python_runs"] = runs
                    elif etype == "answer":
                        assistant_summary = str(chunk.get("message", ""))
                        if chunk.get("follow_up_suggestions"):
                            assistant_payload["follow_up_suggestions"] = chunk.get(
                                "follow_up_suggestions"
                            )
                    elif etype == "notice":
                        notice_msg = str(chunk.get("message", ""))
                        existing_notice = str(assistant_payload.get("notice") or "")
                        if not existing_notice:
                            assistant_payload["notice"] = notice_msg
                        elif notice_msg and notice_msg not in existing_notice:
                            assistant_payload["notice"] = f"{existing_notice}\n\n{notice_msg}"
                        if not assistant_summary:
                            assistant_summary = assistant_payload["notice"]
                        if chunk.get("suggested_alternatives"):
                            assistant_payload["follow_up_suggestions"] = list(
                                chunk["suggested_alternatives"]
                            )
                        notice_meta: dict[str, Any] = {}
                        if chunk.get("suggested_kbs"):
                            notice_meta["suggested_kbs"] = list(chunk["suggested_kbs"])
                        if chunk.get("can_upload_data"):
                            notice_meta["can_upload_data"] = True
                        if chunk.get("original_query"):
                            notice_meta["original_query"] = str(chunk["original_query"])
                        if notice_meta:
                            assistant_payload["notice_meta"] = notice_meta
                    elif etype == "error":
                        error_msg = str(chunk.get("message", ""))
                        assistant_payload["error"] = error_msg
                        assistant_summary = error_msg
                    elif etype == "report_blueprint":
                        assistant_payload["report"] = {
                            "report_id": chunk.get("report_id"),
                            "report_kind": chunk.get("report_kind", "standard"),
                            "knowledge_base_id": chunk.get("knowledge_base_id")
                            or body.knowledge_base_id,
                            "title": chunk.get("title", "智能分析报表"),
                            "subtitle": chunk.get("subtitle", ""),
                            "scope_note": chunk.get("scope_note", ""),
                            "kb_name": chunk.get("kb_name", ""),
                            "generated_at": chunk.get("generated_at", ""),
                            "sections": list(chunk.get("sections") or []),
                        }
                        assistant_summary = str(chunk.get("title", "智能分析报表"))
                    elif etype == "report_section":
                        rep = assistant_payload.get("report")
                        sec = chunk.get("section")
                        if isinstance(rep, dict) and isinstance(sec, dict):
                            stored_sec = dict(sec)
                            if isinstance(stored_sec.get("rows"), list):
                                stored_sec["rows"] = stored_sec["rows"][:200]
                            sections_list = list(rep.get("sections") or [])
                            idx_match = next(
                                (
                                    idx
                                    for idx, item in enumerate(sections_list)
                                    if item.get("id") == stored_sec.get("id")
                                ),
                                None,
                            )
                            if idx_match is not None:
                                sections_list[idx_match] = stored_sec
                            else:
                                sections_list.append(stored_sec)
                            rep["sections"] = sections_list
                    elif etype == "report_anomalies":
                        rep = assistant_payload.get("report")
                        if isinstance(rep, dict):
                            rep["anomalies"] = list(chunk.get("anomalies") or [])
                    elif etype == "report_complete":
                        rep = assistant_payload.get("report")
                        if isinstance(rep, dict):
                            rep["executive_summary"] = chunk.get("executive_summary", "")
                            rep["key_findings"] = list(chunk.get("key_findings") or [])
                            rep["recommendations"] = list(chunk.get("recommendations") or [])
                            if chunk.get("anomalies"):
                                rep["anomalies"] = list(chunk.get("anomalies") or [])
                            if chunk.get("hypotheses"):
                                rep["hypotheses"] = list(chunk.get("hypotheses") or [])
                            if chunk.get("action_items"):
                                rep["action_items"] = list(chunk.get("action_items") or [])
                            if chunk.get("verification_stats"):
                                rep["verification_stats"] = dict(chunk.get("verification_stats") or {})
                            if chunk.get("reflection_count") is not None:
                                rep["reflection_count"] = int(chunk.get("reflection_count") or 0)
                            rep["follow_up_suggestions"] = list(
                                chunk.get("follow_up_suggestions") or []
                            )
                            exec_sum = str(chunk.get("executive_summary", "")).strip()
                            if exec_sum:
                                assistant_summary = f"{rep.get('title', '分析报表')}：{exec_sum}"
                        if chunk.get("follow_up_suggestions"):
                            assistant_payload["follow_up_suggestions"] = chunk.get(
                                "follow_up_suggestions"
                            )
                    yield _sse_frame(chunk)

                # Check if execution paused at a LangGraph interrupt() for HITL clarification
                try:
                    snapshot = await orchestrator_graph.aget_state(config)
                    interrupts = getattr(snapshot, "interrupts", None) or ()
                    if interrupts:
                        payload = getattr(interrupts[0], "value", {}) or {}
                        clarify_evt = {
                            "type": "clarification",
                            "question": payload.get("question", "请确认您的查询口径："),
                            "options": payload.get("options", []),
                            "round": payload.get("round", 1),
                            "session_id": session_id,
                        }
                        assistant_summary = str(clarify_evt["question"])
                        assistant_payload["clarification"] = clarify_evt
                        yield _sse_frame(clarify_evt)
                except Exception as state_exc:
                    logger.warning("aget_state_skipped", error=str(state_exc))

                has_rich_payload = any(
                    assistant_payload.get(k)
                    for k in (
                        "sqls",
                        "results",
                        "chart",
                        "tool_calls",
                        "clarification",
                        "notice",
                        "error",
                        "report",
                    )
                )
                assistant_payload["elapsed_ms"] = max(
                    1, int((time.perf_counter() - started) * 1000)
                )
                if tracker.total_tokens > 0:
                    assistant_payload["usage"] = tracker.to_dict()

                lineage_sqls = list(assistant_payload.get("sqls") or [])
                rep_for_lineage = assistant_payload.get("report")
                if isinstance(rep_for_lineage, dict):
                    for sec in rep_for_lineage.get("sections") or []:
                        if isinstance(sec, dict) and sec.get("sql"):
                            lineage_sqls.append({"sql": sec["sql"]})
                if lineage_sqls:
                    effective_dialect = (
                        kb_scope.dialect if kb_scope is not None else str(catalog.get("dialect") or "postgres")
                    )
                    lineage_meta = {
                        "kb_name": kb_scope.name if kb_scope is not None else str(catalog.get("name") or body.knowledge_base_id),
                        "dialect": effective_dialect,
                        "tables": _extract_tables_from_sqls(lineage_sqls, effective_dialect),
                        "sql_count": len(lineage_sqls),
                        "rls_applied": bool(rls_rules),
                        "masking_applied": bool(mask_rules),
                    }
                    assistant_payload["lineage"] = lineage_meta

                if session_id and (assistant_summary or has_rich_payload):
                    try:
                        assistant_message_id = await repo.append_message(
                            session_id,
                            "assistant",
                            assistant_summary or "处理完成",
                            payload=assistant_payload,
                        )
                    except Exception as persist_exc:
                        logger.warning("assistant_message_persist_skipped", error=str(persist_exc))

                if (
                    cache_eligible
                    and assistant_summary
                    and not assistant_payload.get("error")
                    and not assistant_payload.get("clarification")
                ):
                    query_cache.set(
                        cache_kb_id,
                        body.mode,
                        body.query,
                        policy_fp,
                        {
                            "answer": assistant_summary,
                            "sqls": list(assistant_payload.get("sqls") or []),
                            "results": list(assistant_payload.get("results") or []),
                            "chart": assistant_payload.get("chart"),
                            "lineage": lineage_meta,
                        },
                        ttl_seconds=settings.query_cache_ttl_seconds,
                    )

        except Exception as exc:
            fatal_llm = (
                exc if isinstance(exc, LlmFatalApiError) else classify_llm_api_error(exc)
            )
            if fatal_llm is not None:
                friendly_err = fatal_llm.user_message
            elif isinstance(exc, ExternalDbFriendlyError):
                friendly_err = exc.user_message
            elif is_external_db_connection_error(exc):
                friendly_err = format_external_db_error(exc)
            else:
                friendly_err = str(exc)
            logger.error("chat_stream_error", error=friendly_err, raw_error=str(exc))
            assistant_payload["error"] = friendly_err
            assistant_payload["elapsed_ms"] = max(
                1, int((time.perf_counter() - started) * 1000)
            )
            if tracker.total_tokens > 0:
                assistant_payload["usage"] = tracker.to_dict()
            if not assistant_summary:
                assistant_summary = friendly_err
            if session_id:
                try:
                    await repo.append_message(
                        session_id,
                        "assistant",
                        assistant_summary,
                        payload=assistant_payload,
                    )
                except Exception as persist_exc:
                    logger.warning("assistant_error_persist_skipped", error=str(persist_exc))
            yield _sse_frame({"type": "error", "message": friendly_err})

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            sql_list = list(assistant_payload.get("sqls") or [])
            rep_obj = assistant_payload.get("report")
            if isinstance(rep_obj, dict):
                for sec in rep_obj.get("sections") or []:
                    if isinstance(sec, dict) and sec.get("sql"):
                        sql_list.append({"sql": sec["sql"]})
            first_sql = ""
            if sql_list:
                first_item = sql_list[0]
                if isinstance(first_item, dict):
                    first_sql = str(first_item.get("sql") or "")[:600]
                else:
                    first_sql = str(first_item)[:600]
            err_text = assistant_payload.get("error")
            if err_text:
                audit_status = "error"
            elif assistant_payload.get("clarification"):
                audit_status = "clarification"
            else:
                audit_status = "ok"
            query_preview = (
                body.resume_input.strip()
                if body.resume_input and body.resume_input.strip()
                else body.query.strip()
            )
            async with db_manager.session() as audit_session:
                async with audit_session.begin():
                    audit_session.add(
                        QueryAuditLogModel(
                            id=f"aud_{uuid.uuid4().hex[:16]}",
                            user_id=current_user.id,
                            username=current_user.username,
                            knowledge_base_id=body.knowledge_base_id,
                            session_id=session_id,
                            mode=body.mode,
                            query_text=query_preview[:1000],
                            sql_count=len(sql_list),
                            sql_preview=first_sql,
                            status=audit_status,
                            error_message=str(err_text)[:500] if err_text else None,
                            elapsed_ms=elapsed_ms,
                            prompt_tokens=tracker.prompt_tokens,
                            completion_tokens=tracker.completion_tokens,
                            total_tokens=tracker.total_tokens,
                            llm_calls=tracker.llm_calls,
                            estimated_cost_cny=tracker.estimated_cost_cny,
                        )
                    )
        except Exception as audit_exc:
            logger.warning("audit_log_persist_skipped", error=str(audit_exc))
        finally:
            current_usage_tracker.reset(usage_ctx_token)
            metrics_registry.dec_active_streams()
            span_stack.close()

        done_frame: dict[str, Any] = {
            "type": "done",
            "session_id": session_id,
            "elapsed_ms": elapsed_ms,
            "usage": tracker.to_dict(),
        }
        if cache_hit:
            done_frame["cache_hit"] = True
        if lineage_meta:
            if active_trace_id:
                lineage_meta["trace_id"] = active_trace_id
            done_frame["lineage"] = lineage_meta
        if active_trace_id:
            done_frame["trace_id"] = active_trace_id
        if assistant_message_id:
            done_frame["message_id"] = assistant_message_id
        yield _sse_frame(done_frame)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@chat_router.get("/sessions", response_model=list[SessionSummary])
async def list_sessions(
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[SessionSummary]:
    """List persisted conversation sessions owned by the current user."""
    rows = await repo.list_sessions(owner_id=current_user.id)
    return [SessionSummary(**row) for row in rows]


@chat_router.get("/sessions/shared/{token}")
async def get_shared_session_public(
    token: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> dict[str, Any]:
    """Public read-only view for a shared multi-turn conversation session."""
    async with db_manager.session() as session:
        async with session.begin():
            share = (
                await session.execute(
                    select(SessionShareModel).where(SessionShareModel.token == token.strip())
                )
            ).scalar_one_or_none()
            if share is None or share.is_revoked:
                raise HTTPException(status_code=404, detail="分享链接不存在或已被撤销")
            if share.expires_at is not None and share.expires_at < datetime.now(timezone.utc):
                raise HTTPException(status_code=410, detail="分享链接已过期")
            detail = await repo.get_session_messages(share.session_id, owner_id=share.owner_id)
            if detail is None:
                raise HTTPException(status_code=404, detail="原会话已不存在")
            share.view_count = int(share.view_count or 0) + 1
            messages = list(detail.get("messages") or [])
            if share.hide_sql:
                sanitized_msgs = []
                for m in messages:
                    payload = dict(m.get("payload") or {})
                    payload.pop("sqls", None)
                    sanitized_msgs.append({**m, "payload": payload})
                messages = sanitized_msgs
            return {
                "title": share.title or detail.get("title") or "分享的分析对话",
                "knowledge_base_id": detail.get("knowledge_base_id"),
                "hide_sql": bool(share.hide_sql),
                "view_count": share.view_count,
                "expires_at": share.expires_at.isoformat() if share.expires_at else None,
                "created_at": share.created_at.isoformat() if share.created_at else "",
                "messages": messages,
            }


@chat_router.get("/sessions/{session_id}/export")
async def export_session_endpoint(
    session_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    format: Literal["markdown", "docx"] = Query(default="markdown"),
    include_sql: bool = Query(default=True),
) -> Response:
    """Export a conversation session review as Markdown (.md) or Word (.docx)."""
    detail = await repo.get_session_messages(session_id, owner_id=current_user.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    safe_title = str(detail.get("title") or "analysis-review").strip()[:60]
    if format == "docx":
        docx_bytes = build_session_docx(detail, include_sql=include_sql)
        filename = quote(f"{safe_title}.docx")
        return Response(
            content=docx_bytes,
            media_type=(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )
    md_text = build_session_markdown(detail, include_sql=include_sql)
    filename = quote(f"{safe_title}.md")
    return Response(
        content=md_text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


class SessionShareCreateRequest(BaseModel):
    """Create a read-only share link for a multi-turn conversation session."""

    expires_days: int | None = Field(default=7, ge=1, le=365)
    hide_sql: bool = False
    title: str = Field(default="", max_length=200)


def _serialize_session_share(row: SessionShareModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "session_id": row.session_id,
        "token": row.token,
        "title": row.title or "",
        "hide_sql": bool(row.hide_sql),
        "view_count": int(row.view_count or 0),
        "is_revoked": bool(row.is_revoked),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


@chat_router.get("/sessions/{session_id}/shares")
async def list_session_shares_endpoint(
    session_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List share links created for a conversation session owned by the current user."""
    detail = await repo.get_session_messages(session_id, owner_id=current_user.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    async with db_manager.session() as session:
        rows = (
            (
                await session.execute(
                    select(SessionShareModel)
                    .where(
                        SessionShareModel.session_id == session_id,
                        SessionShareModel.owner_id == current_user.id,
                        SessionShareModel.is_revoked.is_(False),
                    )
                    .order_by(SessionShareModel.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
    return [_serialize_session_share(r) for r in rows]


@chat_router.post("/sessions/{session_id}/shares", status_code=201)
async def create_session_share_endpoint(
    session_id: str,
    body: SessionShareCreateRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Generate a revocable read-only share link for a conversation session."""
    detail = await repo.get_session_messages(session_id, owner_id=current_user.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=body.expires_days)
        if body.expires_days is not None
        else None
    )
    share = SessionShareModel(
        id=f"ss_{uuid.uuid4().hex[:12]}",
        session_id=session_id,
        token=secrets.token_urlsafe(24),
        owner_id=current_user.id,
        title=(body.title or str(detail.get("title") or "")).strip()[:256],
        hide_sql=bool(body.hide_sql),
        expires_at=expires_at,
    )
    async with db_manager.session() as session:
        async with session.begin():
            session.add(share)
            await session.flush()
            result = _serialize_session_share(share)
    return result


@chat_router.delete("/sessions/{session_id}/shares/{share_id}")
async def revoke_session_share_endpoint(
    session_id: str,
    share_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Revoke a previously generated conversation session share link."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(SessionShareModel, share_id)
            if row is None or row.session_id != session_id or row.owner_id != current_user.id:
                raise HTTPException(status_code=404, detail="分享链接不存在")
            row.is_revoked = True
    return {"status": "revoked"}


@chat_router.get("/sessions/{session_id}", response_model=SessionSummary)
async def get_session_detail(
    session_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> SessionSummary:
    """Return a single persisted session with its message history."""
    detail = await repo.get_session_messages(session_id, owner_id=current_user.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return SessionSummary(**detail)


@chat_router.delete("/sessions/{session_id}")
async def remove_session(
    session_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a persisted session, its messages, and its LangGraph checkpoints."""
    deleted = await repo.delete_session(session_id, owner_id=current_user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"status": "ok"}


class SessionRenameRequest(BaseModel):
    """Rename payload for a persisted conversation session."""

    title: str = Field(..., min_length=1, max_length=120)


class SessionBatchDeleteRequest(BaseModel):
    """Batch deletion payload for conversation sessions."""

    session_ids: list[str] = Field(..., min_length=1, max_length=200)


@chat_router.patch("/sessions/{session_id}")
async def rename_session_endpoint(
    session_id: str,
    body: SessionRenameRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Rename a conversation session owned by the current user."""
    cleaned = body.title.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="会话标题不能为空")
    updated = await repo.rename_session(session_id, cleaned, owner_id=current_user.id)
    if not updated:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"id": session_id, "title": cleaned}


@chat_router.post("/sessions/batch-delete")
async def batch_delete_sessions_endpoint(
    body: SessionBatchDeleteRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Delete selected conversation sessions owned by the current user."""
    count = await repo.delete_sessions_bulk(
        owner_id=current_user.id, session_ids=body.session_ids
    )
    return {"status": "deleted", "deleted_count": count}


@chat_router.delete("/sessions")
async def clear_all_sessions_endpoint(
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Delete all conversation sessions owned by the current user."""
    count = await repo.delete_sessions_bulk(owner_id=current_user.id, session_ids=None)
    return {"status": "deleted", "deleted_count": count}
