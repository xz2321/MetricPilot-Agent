"""SSE streaming Multi-Agent chat endpoint with HITL clarification resume and session history."""

import json
import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.types import Command

from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    SqlRunnerFn,
)
from metric_pilot.api.dependencies import (
    get_fast_llm,
    get_llm,
    get_mcp_client,
    get_metadata_repository,
    get_orchestrator_graph,
    get_sql_runner,
)
from metric_pilot.api.schemas import ChatRequest, SessionSummary
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    LlmFatalApiError,
    classify_llm_api_error,
    format_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.logging import get_logger
from metric_pilot.db.repositories import MetadataRepository
from metric_pilot.mcp.client import McpClientManager

logger = get_logger(__name__)

chat_router = APIRouter(prefix="/api", tags=["chat"])


def _sse_frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


@chat_router.post("/chat")
async def chat_stream(
    body: ChatRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    orchestrator_graph: Annotated[Any, Depends(get_orchestrator_graph)],
    sql_runner: Annotated[SqlRunnerFn, Depends(get_sql_runner)],
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
    llm: Annotated[BaseChatModel, Depends(get_llm)],
    fast_llm: Annotated[BaseChatModel, Depends(get_fast_llm)],
) -> StreamingResponse:
    """Stream Multi-Agent steps, HITL clarifications, SQL, charts, and answers via SSE."""

    async def event_generator():
        started = time.perf_counter()
        session_id = body.session_id or uuid.uuid4().hex
        assistant_payload: dict[str, Any] = {"sqls": [], "results": [], "tool_calls": []}
        assistant_summary = ""

        try:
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
                if body.session_id:
                    recent_history = await repo.get_recent_messages(session_id, limit=8)
                session_id = await repo.ensure_session(
                    session_id, body.knowledge_base_id, title=user_text
                )
                await repo.append_message(session_id, "user", user_text)
            except Exception as persist_exc:
                logger.warning("session_persist_skipped", error=str(persist_exc))

            config = {"configurable": {"thread_id": session_id}}
            ctx = OrchestratorContext(
                llm=llm,
                fast_llm=fast_llm,
                sql_runner=sql_runner,
                mcp_client=mcp_client,
                max_clarification_rounds=2,
            )

            if body.resume_input and body.resume_input.strip():
                graph_input: Any = Command(resume=body.resume_input.strip())
            else:
                mcp_cfg_dict = body.mcp_server.model_dump() if body.mcp_server else None
                enabled_tools = (
                    list(body.mcp_server.enabled_tools) if body.mcp_server else []
                )
                graph_input = OrchestratorState(
                    query=body.query.strip(),
                    knowledge_base_id=catalog["id"],
                    knowledge_base_name=catalog["name"],
                    catalog_summary=json.dumps(catalog, ensure_ascii=False, default=str),
                    conversation_history=recent_history,
                    mcp_config=mcp_cfg_dict,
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
            if session_id and (assistant_summary or has_rich_payload):
                try:
                    await repo.append_message(
                        session_id,
                        "assistant",
                        assistant_summary or "处理完成",
                        payload=assistant_payload,
                    )
                except Exception as persist_exc:
                    logger.warning("assistant_message_persist_skipped", error=str(persist_exc))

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

        yield _sse_frame(
            {
                "type": "done",
                "session_id": session_id,
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
        )

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@chat_router.get("/sessions", response_model=list[SessionSummary])
async def list_sessions(
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> list[SessionSummary]:
    """List persisted conversation sessions."""
    rows = await repo.list_sessions()
    return [SessionSummary(**row) for row in rows]


@chat_router.get("/sessions/{session_id}", response_model=SessionSummary)
async def get_session_detail(
    session_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> SessionSummary:
    """Return a single persisted session with its message history."""
    detail = await repo.get_session_messages(session_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return SessionSummary(**detail)


@chat_router.delete("/sessions/{session_id}")
async def remove_session(
    session_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> dict[str, str]:
    """Delete a persisted session, its messages, and its LangGraph checkpoints."""
    deleted = await repo.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"status": "ok"}
