"""External MCP server discovery, encrypted persistence, and multi-user management endpoints."""

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_mcp_client,
)
from metric_pilot.api.schemas import McpToolsRequest
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import McpServerModel, UserModel
from metric_pilot.mcp.client import McpClientManager, McpServerConfig, McpToolDef
from metric_pilot.mcp.security import McpSecurityError, validate_mcp_url
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box

mcp_router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class McpServerCreateRequest(BaseModel):
    """Create payload for a persisted external MCP server."""

    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=500)
    url: str = Field(..., min_length=1, max_length=512)
    token: str | None = Field(default=None, max_length=1024)
    discovered_tools: list[McpToolDef] = Field(default_factory=list)
    enabled_tools: list[str] = Field(default_factory=list)
    is_enabled: bool = True
    visibility: Literal["public", "private"] = "private"


class McpServerUpdateRequest(BaseModel):
    """Update payload for an existing external MCP server."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=500)
    url: str | None = Field(default=None, min_length=1, max_length=512)
    token: str | None = Field(default=None, max_length=1024)
    clear_token: bool = False
    discovered_tools: list[McpToolDef] | None = None
    enabled_tools: list[str] | None = None
    is_enabled: bool | None = None
    visibility: Literal["public", "private"] | None = None


class McpServerSummary(BaseModel):
    """Sanitized MCP server DTO — never exposes bearer token plaintext or ciphertext."""

    id: str
    name: str
    description: str = ""
    url: str
    has_token: bool = False
    discovered_tools: list[McpToolDef] = Field(default_factory=list)
    enabled_tools: list[str] = Field(default_factory=list)
    is_enabled: bool = True
    owner_id: str | None = None
    owner_name: str = ""
    visibility: Literal["public", "private"] = "private"
    can_edit: bool = False
    last_discovered_at: str | None = None
    created_at: str = ""
    updated_at: str = ""


def _secret_key(settings: Settings) -> str:
    return settings.app_secret_key or settings.jwt_secret_key


def _encrypt_token(settings: Settings, token: str | None) -> str | None:
    cleaned = (token or "").strip()
    if not cleaned:
        return None
    return build_secret_box(_secret_key(settings)).encrypt(cleaned)


def _decrypt_token(settings: Settings, token_encrypted: str | None) -> str | None:
    if not token_encrypted:
        return None
    try:
        return build_secret_box(_secret_key(settings)).decrypt(token_encrypted)
    except Exception:
        return None


def _can_access_mcp(row: McpServerModel, user: CurrentUser) -> bool:
    if user.is_admin:
        return True
    if row.visibility == "public":
        return True
    return bool(row.owner_id and row.owner_id == user.id)


def _can_manage_mcp(row: McpServerModel, user: CurrentUser) -> bool:
    if user.is_admin:
        return True
    return bool(row.owner_id and row.owner_id == user.id)


def _normalize_tools(tools: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in tools:
        name = str(item or "").strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def _serialize_server(
    row: McpServerModel, user: CurrentUser, owner_name: str = ""
) -> McpServerSummary:
    raw_discovered = row.discovered_tools_json or []
    discovered = [
        McpToolDef.model_validate(item) for item in raw_discovered if isinstance(item, dict)
    ]
    vis: Literal["public", "private"] = "public" if row.visibility == "public" else "private"
    return McpServerSummary(
        id=row.id,
        name=row.name,
        description=row.description or "",
        url=row.url,
        has_token=bool(row.token_encrypted),
        discovered_tools=discovered,
        enabled_tools=list(row.enabled_tools_json or []),
        is_enabled=bool(row.is_enabled),
        owner_id=row.owner_id,
        owner_name=owner_name,
        visibility=vis,
        can_edit=_can_manage_mcp(row, user),
        last_discovered_at=row.last_discovered_at.isoformat() if row.last_discovered_at else None,
        created_at=row.created_at.isoformat() if row.created_at else "",
        updated_at=row.updated_at.isoformat() if row.updated_at else "",
    )


async def _load_owner_name(session: Any, owner_id: str | None) -> str:
    if not owner_id:
        return ""
    user = await session.get(UserModel, owner_id)
    if user is None:
        return ""
    return user.display_name or user.username


async def resolve_user_mcp_configs(
    db_manager: DatabaseManager,
    settings: Settings,
    current_user: CurrentUser,
    server_ids: list[str],
    *,
    tool_overrides: dict[str, list[str]] | None = None,
) -> list[McpServerConfig]:
    """Load enabled, accessible persisted MCP servers and decrypt bearer tokens for runtime use."""
    cleaned_ids = [sid.strip() for sid in server_ids if sid and sid.strip()]
    if not cleaned_ids:
        return []
    async with db_manager.session() as session:
        rows = (
            await session.execute(
                select(McpServerModel).where(McpServerModel.id.in_(cleaned_ids))
            )
        ).scalars().all()

    by_id = {row.id: row for row in rows}
    configs: list[McpServerConfig] = []
    for sid in cleaned_ids:
        row = by_id.get(sid)
        if row is None or not row.is_enabled:
            continue
        if not _can_access_mcp(row, current_user):
            continue
        enabled = _normalize_tools(list(row.enabled_tools_json or []))
        if tool_overrides is not None and row.id in tool_overrides:
            wanted = {str(t or "").strip() for t in tool_overrides[row.id] if str(t or "").strip()}
            enabled = [t for t in enabled if t in wanted]
        if not enabled:
            continue
        configs.append(
            McpServerConfig(
                id=row.id,
                name=row.name,
                url=row.url,
                token=_decrypt_token(settings, row.token_encrypted),
                enabled_tools=enabled,
            )
        )
    return configs


@mcp_router.post("/tools")
async def discover_mcp_tools(
    body: McpToolsRequest,
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Validate an external Streamable HTTP MCP URL and list its tools."""
    del current_user
    try:
        safe_url = validate_mcp_url(body.url)
    except (McpSecurityError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        tools = await mcp_client.list_tools(
            McpServerConfig(url=safe_url, token=body.token, enabled_tools=[])
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接 MCP 服务失败: {exc}") from exc

    return {"tools": [tool.model_dump() for tool in tools]}


@mcp_router.get("/servers", response_model=list[McpServerSummary])
async def list_mcp_servers(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[McpServerSummary]:
    """List public MCP servers plus the caller's private servers (admins see all)."""
    async with db_manager.session() as session:
        stmt = select(McpServerModel).order_by(McpServerModel.created_at)
        if not current_user.is_admin:
            stmt = stmt.where(
                or_(
                    McpServerModel.visibility == "public",
                    McpServerModel.owner_id == current_user.id,
                )
            )
        rows = (await session.execute(stmt)).scalars().all()
        owner_ids = list({r.owner_id for r in rows if r.owner_id})
        owner_names: dict[str, str] = {}
        if owner_ids:
            owners = (
                await session.execute(
                    select(UserModel).where(UserModel.id.in_(owner_ids))
                )
            ).scalars().all()
            owner_names = {u.id: (u.display_name or u.username) for u in owners}

    return [
        _serialize_server(row, current_user, owner_names.get(row.owner_id or "", ""))
        for row in rows
    ]


@mcp_router.post("/servers", response_model=McpServerSummary, status_code=201)
async def create_mcp_server(
    body: McpServerCreateRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> McpServerSummary:
    """Create a persisted external MCP server with encrypted bearer token."""
    if body.visibility == "public" and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="仅管理员可创建公共 MCP 服务")

    try:
        safe_url = validate_mcp_url(body.url)
    except (McpSecurityError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    now = datetime.now(timezone.utc)
    server_id = f"mcp_{uuid.uuid4().hex[:12]}"
    row = McpServerModel(
        id=server_id,
        name=body.name.strip(),
        description=body.description.strip(),
        url=safe_url,
        token_encrypted=_encrypt_token(settings, body.token),
        discovered_tools_json=[t.model_dump() for t in body.discovered_tools],
        enabled_tools_json=_normalize_tools(body.enabled_tools),
        is_enabled=bool(body.is_enabled),
        owner_id=current_user.id,
        visibility=body.visibility,
        last_discovered_at=now if body.discovered_tools else None,
        created_at=now,
        updated_at=now,
    )
    async with db_manager.session() as session:
        session.add(row)
        if row.visibility == "public":
            await record_admin_audit(
                session,
                actor=current_user,
                action="mcp.create",
                target_type="mcp_server",
                target_id=row.id,
                detail={"name": row.name, "visibility": row.visibility},
            )
        await session.commit()
        owner_name = await _load_owner_name(session, row.owner_id)
    return _serialize_server(row, current_user, owner_name)


@mcp_router.patch("/servers/{server_id}", response_model=McpServerSummary)
async def update_mcp_server(
    server_id: str,
    body: McpServerUpdateRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> McpServerSummary:
    """Update MCP server metadata, URL, encrypted token, enabled tools, or visibility."""
    async with db_manager.session() as session:
        row = await session.get(McpServerModel, server_id)
        if row is None:
            raise HTTPException(status_code=404, detail="MCP 服务不存在")
        if not _can_manage_mcp(row, current_user):
            raise HTTPException(status_code=403, detail="无权修改该 MCP 服务")

        if body.visibility is not None and body.visibility != row.visibility:
            if not current_user.is_admin:
                raise HTTPException(status_code=403, detail="仅管理员可切换 MCP 公共/私有权限")
            row.visibility = body.visibility

        if body.url is not None:
            try:
                row.url = validate_mcp_url(body.url)
            except (McpSecurityError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        if body.name is not None:
            row.name = body.name.strip()
        if body.description is not None:
            row.description = body.description.strip()
        if body.clear_token:
            row.token_encrypted = None
        elif body.token is not None and body.token.strip():
            row.token_encrypted = _encrypt_token(settings, body.token)
        if body.discovered_tools is not None:
            row.discovered_tools_json = [t.model_dump() for t in body.discovered_tools]
            row.last_discovered_at = datetime.now(timezone.utc)
        if body.enabled_tools is not None:
            row.enabled_tools_json = _normalize_tools(body.enabled_tools)
        if body.is_enabled is not None:
            row.is_enabled = bool(body.is_enabled)

        row.updated_at = datetime.now(timezone.utc)
        if row.visibility == "public" or body.visibility == "public":
            await record_admin_audit(
                session,
                actor=current_user,
                action="mcp.update",
                target_type="mcp_server",
                target_id=row.id,
                detail={"name": row.name, "visibility": row.visibility, "is_enabled": row.is_enabled},
            )
        await session.commit()
        owner_name = await _load_owner_name(session, row.owner_id)
    return _serialize_server(row, current_user, owner_name)


@mcp_router.post("/servers/{server_id}/discover", response_model=McpServerSummary)
async def rediscover_mcp_server_tools(
    server_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> McpServerSummary:
    """Reconnect to a saved MCP server using its stored token and refresh discovered tools."""
    async with db_manager.session() as session:
        row = await session.get(McpServerModel, server_id)
        if row is None:
            raise HTTPException(status_code=404, detail="MCP 服务不存在")
        if not _can_manage_mcp(row, current_user):
            raise HTTPException(status_code=403, detail="无权刷新该 MCP 服务")

        token = _decrypt_token(settings, row.token_encrypted)
        try:
            safe_url = validate_mcp_url(row.url)
            tools = await mcp_client.list_tools(
                McpServerConfig(id=row.id, name=row.name, url=safe_url, token=token)
            )
        except (McpSecurityError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"连接 MCP 服务失败: {exc}") from exc

        row.discovered_tools_json = [t.model_dump() for t in tools]
        valid_names = {t.name for t in tools}
        existing_enabled = list(row.enabled_tools_json or [])
        if existing_enabled:
            row.enabled_tools_json = [n for n in existing_enabled if n in valid_names]
        now = datetime.now(timezone.utc)
        row.last_discovered_at = now
        row.updated_at = now
        await session.commit()
        owner_name = await _load_owner_name(session, row.owner_id)
    return _serialize_server(row, current_user, owner_name)


@mcp_router.delete("/servers/{server_id}")
async def delete_mcp_server(
    server_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a saved MCP server."""
    async with db_manager.session() as session:
        row = await session.get(McpServerModel, server_id)
        if row is None:
            raise HTTPException(status_code=404, detail="MCP 服务不存在")
        if not _can_manage_mcp(row, current_user):
            raise HTTPException(status_code=403, detail="无权删除该 MCP 服务")
        if row.visibility == "public":
            await record_admin_audit(
                session,
                actor=current_user,
                action="mcp.delete",
                target_type="mcp_server",
                target_id=row.id,
                detail={"name": row.name, "visibility": row.visibility},
            )
        await session.delete(row)
        await session.commit()
    return {"status": "deleted"}
