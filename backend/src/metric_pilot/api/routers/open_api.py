"""Open API keys (mp_sk_...) management, sync /ask API, and bidirectional ChatOps webhooks."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from metric_pilot.agents.orchestrator import OrchestratorContext, OrchestratorState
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
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import ApiKeyModel, QueryAuditLogModel, UserModel
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.mcp.client import McpClientManager
from metric_pilot.observability.metrics import (
    TokenUsageTracker,
    current_usage_tracker,
    metrics_registry,
)
from metric_pilot.reports.scheduler import validate_webhook_url
from metric_pilot.security.auth import CurrentUser

open_api_router = APIRouter(tags=["open-api"])
logger = get_logger(__name__)

_AT_MENTION_RE = re.compile(r"@_user_\d+\s*|@[^\s@]+\s*")


def verify_feishu_token(payload: dict[str, Any], expected_token: str) -> bool:
    """Verify Feishu event subscription verification token using constant-time compare."""
    expected = (expected_token or "").strip()
    if not expected:
        return True
    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    provided = str(header.get("token") or payload.get("token") or "").strip()
    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


def verify_dingtalk_signature(
    timestamp: str,
    sign: str,
    secret: str,
    *,
    now_ms: int | None = None,
) -> bool:
    """Verify DingTalk outgoing robot HMAC-SHA256 timestamp + signature."""
    sec = (secret or "").strip()
    if not sec:
        return True
    ts = (timestamp or "").strip()
    sig = (sign or "").strip()
    if not ts or not sig:
        return False
    try:
        ts_ms = int(ts)
    except ValueError:
        return False
    current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    if abs(current_ms - ts_ms) > 3_600_000:
        return False
    string_to_sign = f"{ts}\n{sec}".encode()
    expected = base64.b64encode(hmac.new(sec.encode("utf-8"), string_to_sign, hashlib.sha256).digest()).decode("utf-8")
    return hmac.compare_digest(sig, expected)


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def _serialize_api_key(row: ApiKeyModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "key_prefix": row.key_prefix,
        "scopes": list(row.scopes or []),
        "is_active": bool(row.is_active),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "request_count": int(row.request_count or 0),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


class CreateApiKeyRequest(BaseModel):
    """Create a personal API key inheriting the owner's RBAC/RLS permissions."""

    name: str = Field(..., min_length=1, max_length=100)
    expires_days: int | None = Field(default=90, ge=1, le=3650)
    scopes: list[str] = Field(default_factory=lambda: ["chat", "query", "catalog"])


@open_api_router.get("/api/api-keys")
async def list_api_keys(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> list[dict[str, Any]]:
    """List API keys owned by the current authenticated user."""
    if current_user.auth_via == "api_key":
        raise HTTPException(status_code=403, detail="API Key 管理接口仅允许登录会话调用")
    async with db_manager.session() as session:
        rows = (
            (
                await session.execute(
                    select(ApiKeyModel)
                    .where(ApiKeyModel.user_id == current_user.id)
                    .order_by(ApiKeyModel.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
    return [_serialize_api_key(r) for r in rows]


@open_api_router.post("/api/api-keys", status_code=201)
async def create_api_key(
    body: CreateApiKeyRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Generate a new mp_sk_... API key. Plaintext key is only returned once."""
    if current_user.auth_via == "api_key":
        raise HTTPException(status_code=403, detail="API Key 管理接口仅允许登录会话调用")
    plaintext = f"mp_sk_{secrets.token_hex(16)}"
    key_prefix = f"{plaintext[:12]}...{plaintext[-4:]}"
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=body.expires_days)
        if body.expires_days is not None
        else None
    )
    row = ApiKeyModel(
        id=f"ak_{uuid.uuid4().hex[:12]}",
        user_id=current_user.id,
        name=body.name.strip()[:128],
        key_prefix=key_prefix,
        key_hash=hash_api_key(plaintext),
        scopes=body.scopes or ["chat", "query", "catalog"],
        is_active=True,
        expires_at=expires_at,
    )
    async with db_manager.session() as session:
        async with session.begin():
            session.add(row)
            await session.flush()
            data = _serialize_api_key(row)
    data["api_key"] = plaintext
    return data


@open_api_router.delete("/api/api-keys/{key_id}")
async def revoke_api_key(
    key_id: str,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Revoke and delete an API key owned by the current user (or any key for admin)."""
    if current_user.auth_via == "api_key":
        raise HTTPException(status_code=403, detail="API Key 管理接口仅允许登录会话调用")
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(ApiKeyModel, key_id)
            if row is None or (row.user_id != current_user.id and not current_user.is_admin):
                raise HTTPException(status_code=404, detail="API Key 不存在")
            row.is_active = False
            await session.delete(row)
    return {"status": "revoked"}


class OpenAskRequest(BaseModel):
    """Non-streaming analytical query API for ERP/CRM integrations and ChatOps bots."""

    query: str = Field(..., min_length=1, max_length=2000)
    knowledge_base_id: str | None = Field(default=None, max_length=64)
    mode: Literal["auto", "report", "autonomous"] = "auto"


async def _run_sync_ask(
    *,
    query: str,
    knowledge_base_id: str | None,
    mode: str,
    current_user: CurrentUser,
    repo: MetadataRepository,
    db_manager: DatabaseManager,
    orchestrator_graph: Any,
    sql_runner: Any,
    mcp_client: McpClientManager,
    llm: Any,
    fast_llm: Any,
    settings: Settings | None = None,
    audit_mode: str = "open_api",
) -> dict[str, Any]:
    started = time.perf_counter()
    target_kb_id = (knowledge_base_id or "").strip()
    if not target_kb_id:
        accessible = await repo.list_knowledge_bases(
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )
        if not accessible:
            raise HTTPException(status_code=404, detail="当前账号无可用的知识库")
        target_kb_id = str(accessible[0]["id"])

    scope = await repo.get_knowledge_base_scope(target_kb_id)
    if scope is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    if not can_access_kb(
        scope,
        current_user.id,
        current_user.is_admin,
        user_department_ids=current_user.department_ids,
    ):
        raise HTTPException(status_code=403, detail="无权访问该知识库")

    catalog = await repo.get_knowledge_base_catalog(target_kb_id)
    if catalog is None:
        raise HTTPException(status_code=404, detail="知识库目录加载失败")

    user_prefs_text = ""
    try:
        async with db_manager.session() as u_session:
            u_row = await u_session.get(UserModel, current_user.id)
            if u_row is not None:
                user_prefs_text = format_user_preferences_prompt(
                    getattr(u_row, "preferences_json", None)
                )
            user_quota = getattr(u_row, "daily_token_quota", None) if u_row is not None else None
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
                    await u_session.scalar(
                        select(func.coalesce(func.sum(QueryAuditLogModel.total_tokens), 0)).where(
                            QueryAuditLogModel.user_id == current_user.id,
                            QueryAuditLogModel.created_at >= today_start,
                        )
                    )
                    or 0
                )
                if used_tokens >= effective_quota:
                    metrics_registry.record_quota_rejection()
                    raise HTTPException(
                        status_code=429,
                        detail=(
                            f"今日 Token 配额已用尽（已用 {used_tokens:,} / 限额 {effective_quota:,}），"
                            "请明日再试或联系管理员调整配额。"
                        ),
                    )
    except HTTPException:
        raise
    except Exception:
        user_prefs_text = ""

    tracker = TokenUsageTracker()
    tok = current_usage_tracker.set(tracker)
    sqls: list[str] = []
    results: list[dict[str, Any]] = []
    chart: dict[str, Any] | None = None
    answer = ""
    follow_ups: list[str] = []
    audit_status = "succeeded"
    err_text: str | None = None

    try:
        graph_input = OrchestratorState(
            query=query.strip(),
            knowledge_base_id=catalog["id"],
            knowledge_base_name=catalog["name"],
            catalog_summary=json.dumps(catalog, ensure_ascii=False, default=str),
            conversation_history=[],
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=list(current_user.department_ids),
            user_preferences=user_prefs_text,
            mcp_config=None,
            enabled_mcp_tools=[],
            allow_clarification=False,
            clarification_round=0,
            max_clarification_rounds=0,
            report_mode=(mode == "report"),
            autonomous_mode=(mode == "autonomous"),
        )
        ctx = OrchestratorContext(
            llm=llm,
            fast_llm=fast_llm,
            sql_runner=sql_runner,
            mcp_client=mcp_client,
            mcp_configs=[],
            max_clarification_rounds=0,
        )
        async for chunk in orchestrator_graph.astream(
            input=graph_input,
            config={"configurable": {"thread_id": f"open_{uuid.uuid4().hex[:16]}"}},
            context=ctx,
            stream_mode="custom",
        ):
            if not isinstance(chunk, dict):
                continue
            etype = chunk.get("type")
            if etype == "sql" and chunk.get("sql"):
                sqls.append(str(chunk["sql"]))
            elif etype == "result":
                results.append(
                    {
                        "columns": list(chunk.get("columns") or []),
                        "rows": list(chunk.get("rows") or [])[:200],
                        "row_count": int(chunk.get("row_count", len(chunk.get("rows") or []))),
                    }
                )
            elif etype == "chart":
                chart = {k: v for k, v in chunk.items() if k != "type"}
            elif etype == "answer" and chunk.get("message"):
                answer = str(chunk["message"])
            elif etype == "suggestions" and isinstance(chunk.get("items"), list):
                follow_ups = [str(i) for i in chunk["items"]]
    except Exception as exc:
        audit_status = "failed"
        err_text = str(exc)
        raise
    finally:
        current_usage_tracker.reset(tok)
        elapsed_audit_ms = max(1, int((time.perf_counter() - started) * 1000))
        try:
            async with db_manager.session() as audit_session:
                async with audit_session.begin():
                    audit_session.add(
                        QueryAuditLogModel(
                            id=f"aud_{uuid.uuid4().hex[:16]}",
                            user_id=current_user.id,
                            username=current_user.username,
                            knowledge_base_id=catalog["id"],
                            session_id=f"open_{uuid.uuid4().hex[:12]}",
                            mode=audit_mode,
                            query_text=query.strip()[:1000],
                            sql_count=len(sqls),
                            sql_preview=(sqls[0][:500] if sqls else None),
                            status=audit_status,
                            error_message=err_text[:500] if err_text else None,
                            elapsed_ms=elapsed_audit_ms,
                            prompt_tokens=tracker.prompt_tokens,
                            completion_tokens=tracker.completion_tokens,
                            total_tokens=tracker.total_tokens,
                            llm_calls=tracker.llm_calls,
                            estimated_cost_cny=tracker.estimated_cost_cny,
                        )
                    )
        except Exception:
            pass

    return {
        "knowledge_base_id": catalog["id"],
        "knowledge_base_name": catalog["name"],
        "answer": answer,
        "sqls": sqls,
        "results": results,
        "chart": chart,
        "follow_up_suggestions": follow_ups,
        "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
        "usage": tracker.to_dict(),
    }


@open_api_router.post("/api/open/v1/ask")
async def open_ask_endpoint(
    body: OpenAskRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    orchestrator_graph: Annotated[Any, Depends(get_orchestrator_graph)],
    sql_runner: Annotated[Any, Depends(get_sql_runner)],
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
    llm: Annotated[Any, Depends(get_llm)],
    fast_llm: Annotated[Any, Depends(get_fast_llm)],
) -> dict[str, Any]:
    """Synchronous Open API query endpoint authenticated via JWT or mp_sk_... API Key."""
    if not (current_user.has_scope("chat") or current_user.has_scope("query")):
        raise HTTPException(status_code=403, detail="当前 API Key 缺少问数权限范围")
    return await _run_sync_ask(
        query=body.query,
        knowledge_base_id=body.knowledge_base_id,
        mode=body.mode,
        current_user=current_user,
        repo=repo,
        db_manager=db_manager,
        orchestrator_graph=orchestrator_graph,
        sql_runner=sql_runner,
        mcp_client=mcp_client,
        llm=llm,
        fast_llm=fast_llm,
        settings=settings,
        audit_mode="open_api",
    )


def extract_chatops_query(platform: str, payload: dict[str, Any]) -> str:
    """Extract clean natural-language question from Feishu/DingTalk/WeCom/generic payloads."""
    raw_text = ""
    if platform == "feishu":
        event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
        msg = event.get("message") if isinstance(event.get("message"), dict) else {}
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            try:
                parsed = json.loads(content)
                raw_text = str(parsed.get("text") or "")
            except Exception:
                raw_text = content
    elif platform == "dingtalk":
        text_obj = payload.get("text") if isinstance(payload.get("text"), dict) else {}
        raw_text = str(text_obj.get("content") or payload.get("content") or "")
    elif platform == "wecom":
        text_obj = payload.get("text") if isinstance(payload.get("text"), dict) else {}
        raw_text = str(text_obj.get("content") or payload.get("Content") or "")

    if not raw_text:
        raw_text = str(payload.get("query") or payload.get("text") or payload.get("message") or "")
    return _AT_MENTION_RE.sub("", raw_text).strip()


def format_chatops_reply(platform: str, kb_name: str, query: str, result: dict[str, Any]) -> dict[str, Any]:
    """Format analysis answer into platform-native interactive card or markdown payload."""
    answer = str(result.get("answer") or "未生成有效结论")
    elapsed_s = round(int(result.get("elapsed_ms") or 0) / 1000.0, 1)
    footer = f"知识库：{kb_name} | 耗时：{elapsed_s}s"
    if platform == "feishu":
        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": f"MetricPilot · {query[:40]}"},
                    "template": "indigo",
                },
                "elements": [
                    {"tag": "markdown", "content": answer[:3500]},
                    {"tag": "note", "elements": [{"tag": "plain_text", "content": footer}]},
                ],
            },
        }
    if platform == "dingtalk":
        return {
            "msgtype": "markdown",
            "markdown": {
                "title": f"MetricPilot · {query[:30]}",
                "text": f"### MetricPilot 智能问数\n\n**问题**：{query}\n\n{answer[:3500]}\n\n> {footer}",
            },
        }
    if platform == "wecom":
        return {
            "msgtype": "markdown",
            "markdown": {
                "content": f"### MetricPilot 智能问数\n> **问题**：{query}\n\n{answer[:3500]}\n\n*{footer}*"
            },
        }
    return {
        "platform": platform,
        "query": query,
        "reply": answer,
        "meta": footer,
        "result": result,
    }


@open_api_router.post("/api/open/v1/chatops/{platform}")
async def chatops_webhook_endpoint(
    platform: Literal["feishu", "dingtalk", "wecom", "generic"],
    request: Request,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    orchestrator_graph: Annotated[Any, Depends(get_orchestrator_graph)],
    sql_runner: Annotated[Any, Depends(get_sql_runner)],
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
    llm: Annotated[Any, Depends(get_llm)],
    fast_llm: Annotated[Any, Depends(get_fast_llm)],
    kb_id: str | None = Query(default=None, alias="knowledge_base_id"),
) -> dict[str, Any]:
    """Bidirectional ChatOps bot webhook for Feishu, DingTalk, WeCom, and generic callers."""
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="无效的 JSON 请求体") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    # Feishu event subscription URL verification handshake (no auth needed)
    if platform == "feishu" and payload.get("type") == "url_verification" and payload.get("challenge"):
        expected_feishu = getattr(settings, "chatops_feishu_verification_token", "")
        if not verify_feishu_token(payload, expected_feishu):
            raise HTTPException(status_code=401, detail="飞书 Verification Token 校验失败")
        return {"challenge": payload["challenge"]}

    if platform == "feishu":
        expected_feishu = getattr(settings, "chatops_feishu_verification_token", "")
        if expected_feishu and not verify_feishu_token(payload, expected_feishu):
            raise HTTPException(status_code=401, detail="飞书 Verification Token 校验失败")
    elif platform == "dingtalk":
        expected_ding = getattr(settings, "chatops_dingtalk_secret", "")
        if expected_ding:
            ts = request.headers.get("timestamp") or ""
            sig = request.headers.get("sign") or ""
            if not verify_dingtalk_signature(ts, sig, expected_ding):
                raise HTTPException(status_code=401, detail="钉钉 HMAC-SHA256 签名校验失败")

    current_user = await get_current_user(request, db_manager, settings)
    if not (current_user.has_scope("chat") or current_user.has_scope("query")):
        raise HTTPException(status_code=403, detail="当前 API Key 缺少问数权限范围")
    query_text = extract_chatops_query(platform, payload)
    if not query_text:
        raise HTTPException(status_code=400, detail="未能从回调消息中提取提问内容")

    target_kb = kb_id or (
        str(payload.get("knowledge_base_id") or "").strip() or None
    )
    result = await _run_sync_ask(
        query=query_text,
        knowledge_base_id=target_kb,
        mode="auto",
        current_user=current_user,
        repo=repo,
        db_manager=db_manager,
        orchestrator_graph=orchestrator_graph,
        sql_runner=sql_runner,
        mcp_client=mcp_client,
        llm=llm,
        fast_llm=fast_llm,
        settings=settings,
        audit_mode=f"chatops_{platform}",
    )
    reply_payload = format_chatops_reply(
        platform,
        str(result.get("knowledge_base_name") or target_kb or ""),
        query_text,
        result,
    )
    if platform == "feishu":
        feishu_hook = (getattr(settings, "chatops_feishu_reply_webhook", "") or "").strip()
        if feishu_hook:
            try:
                validate_webhook_url(
                    feishu_hook,
                    allow_private_net=bool(getattr(settings, "webhook_allow_private_net", False)),
                )
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.post(feishu_hook, json=reply_payload)
            except Exception as hook_exc:
                logger.warning("feishu_reply_webhook_failed", error=str(hook_exc))
    return reply_payload
