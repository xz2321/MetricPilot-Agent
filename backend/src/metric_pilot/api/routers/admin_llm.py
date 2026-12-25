"""Administrator endpoints for runtime LLM provider configs, probing, and hot reload."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field
from sqlalchemy import desc, select, update

from metric_pilot.agents.llm import create_chat_model_from_config
from metric_pilot.agents.llm_runtime import (
    load_active_llm_pair,
    mask_api_key,
    reload_runtime_llms,
)
from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import LlmConfigModel
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box

admin_llm_router = APIRouter()

class LlmConfigCreateRequest(BaseModel):
    """Create a runtime-editable OpenAI-compatible LLM provider configuration."""

    name: str = Field(..., min_length=1, max_length=128)
    provider: str = Field(default="openai_compatible", max_length=32)
    tier: Literal["strong", "fast"] = "strong"
    base_url: str = Field(..., min_length=1, max_length=512)
    model_name: str = Field(..., min_length=1, max_length=128)
    api_key: str = Field(default="", max_length=512)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    timeout_seconds: int = Field(default=60, ge=5, le=300)
    is_active: bool = False


class LlmConfigUpdateRequest(BaseModel):
    """Update an existing runtime LLM provider configuration."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    provider: str | None = Field(default=None, max_length=32)
    tier: Literal["strong", "fast"] | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    model_name: str | None = Field(default=None, min_length=1, max_length=128)
    api_key: str | None = Field(default=None, max_length=512)
    clear_api_key: bool = False
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    is_active: bool | None = None


class LlmConfigTestRequest(BaseModel):
    """Test connectivity against either a saved LLM config or inline form parameters."""

    config_id: str | None = Field(default=None, max_length=64)
    base_url: str = Field(default="", max_length=512)
    model_name: str = Field(default="", max_length=128)
    api_key: str = Field(default="", max_length=512)
    timeout_seconds: int = Field(default=20, ge=5, le=120)


def _validate_llm_base_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise HTTPException(status_code=400, detail="API Base URL 必须以 http:// 或 https:// 开头")
    return cleaned


def _serialize_llm_config(row: LlmConfigModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "tier": "fast" if row.tier == "fast" else "strong",
        "base_url": row.base_url,
        "model_name": row.model_name,
        "has_api_key": bool(row.api_key_encrypted),
        "api_key_preview": row.api_key_preview or "",
        "temperature": float(row.temperature or 0.0),
        "timeout_seconds": int(row.timeout_seconds or 60),
        "is_active": bool(row.is_active),
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


@admin_llm_router.get("/llm-configs")
async def list_llm_configs(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """List saved LLM provider configs and show the currently active Strong/Fast models."""
    del admin
    async with db_manager.session() as session:
        rows = (
            await session.execute(
                select(LlmConfigModel).order_by(
                    desc(LlmConfigModel.is_active), desc(LlmConfigModel.updated_at)
                )
            )
        ).scalars().all()
    _, _, effective = await load_active_llm_pair(db_manager, settings)
    return {
        "effective": effective,
        "items": [_serialize_llm_config(r) for r in rows],
    }


@admin_llm_router.post("/llm-configs/test")
async def test_llm_config(
    body: LlmConfigTestRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Perform a minimal one-turn connectivity probe against an OpenAI-compatible LLM endpoint."""
    import time

    del admin
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    base_url = body.base_url.strip()
    model_name = body.model_name.strip()
    api_key = body.api_key.strip()
    timeout_sec = max(5, min(60, int(body.timeout_seconds or 20)))

    if body.config_id:
        async with db_manager.session() as session:
            row = await session.get(LlmConfigModel, body.config_id)
            if row is None:
                raise HTTPException(status_code=404, detail="模型配置不存在")
            base_url = base_url or row.base_url
            model_name = model_name or row.model_name
            if not api_key and row.api_key_encrypted:
                api_key = secret_box.decrypt(row.api_key_encrypted)

    if not base_url or not model_name:
        raise HTTPException(status_code=400, detail="请填写 Base URL 和模型名称")
    safe_url = _validate_llm_base_url(base_url)

    started = time.perf_counter()
    try:
        client = create_chat_model_from_config(
            model_name=model_name,
            base_url=safe_url,
            api_key=api_key or "not-configured",
            temperature=0.0,
            timeout_seconds=timeout_sec,
            tier="fast",
            settings=settings,
        )
        resp = await client.ainvoke([HumanMessage(content="请仅回复 OK")])
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        reply = str(resp.content or "").strip()[:120]
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "model_name": model_name,
            "reply_preview": reply,
            "error": None,
        }
    except Exception as exc:
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model_name": model_name,
            "reply_preview": "",
            "error": str(exc)[:300],
        }


@admin_llm_router.post("/llm-configs", status_code=201)
async def create_llm_config(
    request: Request,
    body: LlmConfigCreateRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Create a runtime LLM config with encrypted API key and optional immediate activation."""
    safe_url = _validate_llm_base_url(body.base_url)
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    raw_key = body.api_key.strip()
    enc_key = secret_box.encrypt(raw_key) if raw_key else None
    preview = mask_api_key(raw_key)

    async with db_manager.session() as session:
        async with session.begin():
            if body.is_active:
                await session.execute(
                    update(LlmConfigModel)
                    .where(LlmConfigModel.tier == body.tier)
                    .values(is_active=False)
                )
            row = LlmConfigModel(
                id=f"llm_{uuid.uuid4().hex[:10]}",
                name=body.name.strip(),
                provider=body.provider.strip() or "openai_compatible",
                tier=body.tier,
                base_url=safe_url,
                model_name=body.model_name.strip(),
                api_key_encrypted=enc_key,
                api_key_preview=preview,
                temperature=float(body.temperature),
                timeout_seconds=int(body.timeout_seconds),
                is_active=bool(body.is_active),
            )
            session.add(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="llm_config.create",
                target_type="llm_config",
                target_id=row.id,
                detail={
                    "name": row.name,
                    "tier": row.tier,
                    "model_name": row.model_name,
                    "is_active": row.is_active,
                },
            )
        await session.refresh(row)

    if body.is_active:
        try:
            await reload_runtime_llms(request.app, db_manager, settings)
        except Exception:
            pass
    return _serialize_llm_config(row)


@admin_llm_router.patch("/llm-configs/{cfg_id}")
async def update_llm_config(
    cfg_id: str,
    request: Request,
    body: LlmConfigUpdateRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Update a saved LLM config and hot-reload runtime clients without restarting."""
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(LlmConfigModel, cfg_id)
            if row is None:
                raise HTTPException(status_code=404, detail="模型配置不存在")
            target_tier = body.tier or row.tier
            if body.is_active is True:
                await session.execute(
                    update(LlmConfigModel)
                    .where(LlmConfigModel.tier == target_tier, LlmConfigModel.id != cfg_id)
                    .values(is_active=False)
                )
            if body.name is not None:
                row.name = body.name.strip()
            if body.provider is not None:
                row.provider = body.provider.strip() or "openai_compatible"
            if body.tier is not None:
                row.tier = body.tier
            if body.base_url is not None:
                row.base_url = _validate_llm_base_url(body.base_url)
            if body.model_name is not None:
                row.model_name = body.model_name.strip()
            if body.clear_api_key:
                row.api_key_encrypted = None
                row.api_key_preview = ""
            elif body.api_key is not None and body.api_key.strip():
                raw_key = body.api_key.strip()
                row.api_key_encrypted = secret_box.encrypt(raw_key)
                row.api_key_preview = mask_api_key(raw_key)
            if body.temperature is not None:
                row.temperature = float(body.temperature)
            if body.timeout_seconds is not None:
                row.timeout_seconds = int(body.timeout_seconds)
            if body.is_active is not None:
                row.is_active = bool(body.is_active)
            await record_admin_audit(
                session,
                actor=admin,
                action="llm_config.update",
                target_type="llm_config",
                target_id=cfg_id,
                detail={
                    "name": row.name,
                    "tier": row.tier,
                    "model_name": row.model_name,
                    "is_active": row.is_active,
                },
            )
        await session.refresh(row)

    try:
        await reload_runtime_llms(request.app, db_manager, settings)
    except Exception:
        pass
    return _serialize_llm_config(row)


@admin_llm_router.delete("/llm-configs/{cfg_id}")
async def delete_llm_config(
    cfg_id: str,
    request: Request,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, str]:
    """Delete a saved LLM config and reload runtime fallback clients if needed."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(LlmConfigModel, cfg_id)
            if row is None:
                raise HTTPException(status_code=404, detail="模型配置不存在")
            cfg_name = row.name
            await session.delete(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="llm_config.delete",
                target_type="llm_config",
                target_id=cfg_id,
                detail={"name": cfg_name},
            )
    try:
        await reload_runtime_llms(request.app, db_manager, settings)
    except Exception:
        pass
    return {"status": "ok"}
