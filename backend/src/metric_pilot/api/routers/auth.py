"""User authentication endpoints: register, login, profile, and password change."""

import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from metric_pilot.api.dependencies import get_app_settings, get_current_user, get_db_manager
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import UserModel
from metric_pilot.security.auth import (
    CurrentUser,
    create_access_token,
    decode_access_token,
    hash_password,
    token_blacklist,
    verify_password,
)
from metric_pilot.security.rate_limit import auth_rate_limiter

auth_router = APIRouter(prefix="/api/auth", tags=["auth"])

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


def _client_ip(request: Request, settings: Settings) -> str:
    if bool(getattr(settings, "trust_proxy_headers", False)):
        forwarded = request.headers.get("x-forwarded-for", "").strip()
        if forwarded:
            return forwarded.split(",", 1)[0].strip() or "unknown"
    return request.client.host if request.client else "unknown"


class RegisterRequest(BaseModel):
    """Public self-registration payload (always creates a standard user)."""

    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=64)


class LoginRequest(BaseModel):
    """Username and password sign-in payload."""

    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    """Authenticated user's password update request."""

    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


def _user_dict(user: UserModel) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": "admin" if user.role == "admin" else "user",
        "is_active": bool(user.is_active),
    }


@auth_router.post("/register", status_code=201)
async def register_user(
    request: Request,
    body: RegisterRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Register a new standard user and issue an access token."""
    ip = _client_ip(request, settings)
    reg_key = f"register_ip:{ip}"
    retry = auth_rate_limiter.check(
        reg_key,
        settings.auth_register_max_attempts,
        settings.auth_rate_window_seconds,
    )
    if retry > 0:
        raise HTTPException(
            status_code=429,
            detail=f"注册请求过于频繁，请 {retry} 秒后再试",
            headers={"Retry-After": str(retry)},
        )
    auth_rate_limiter.hit(reg_key, settings.auth_rate_window_seconds)

    username = body.username.strip()
    if not _USERNAME_RE.match(username):
        raise HTTPException(
            status_code=400,
            detail="用户名须为 3~32 位字母、数字、下划线、点或短横线",
        )
    display_name = body.display_name.strip() or username

    async with db_manager.session() as session:
        existing = (
            await session.execute(select(UserModel).where(UserModel.username == username))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="该用户名已被注册")

        user = UserModel(
            id=f"user_{uuid.uuid4().hex[:12]}",
            username=username,
            display_name=display_name,
            password_hash=hash_password(body.password),
            role="user",
            is_active=True,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    token = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        display_name=user.display_name,
        settings=settings,
        token_version=int(getattr(user, "token_version", 1) or 1),
    )
    return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}


@auth_router.post("/login")
async def login_user(
    request: Request,
    body: LoginRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Authenticate a user by username and password and issue a JWT."""
    username = body.username.strip()
    ip = _client_ip(request, settings)
    acct_key = f"login_acct:{ip}:{username.lower()}"
    user_key = f"login_user:{username.lower()}"
    ip_key = f"login_ip:{ip}"
    window = settings.auth_rate_window_seconds
    retry_acct = auth_rate_limiter.check(acct_key, settings.auth_login_max_attempts, window)
    retry_user = auth_rate_limiter.check(user_key, settings.auth_login_max_attempts * 2, window)
    retry_ip = auth_rate_limiter.check(ip_key, settings.auth_login_max_attempts * 3, window)
    retry = max(retry_acct, retry_user, retry_ip)
    if retry > 0:
        raise HTTPException(
            status_code=429,
            detail=f"登录尝试过于频繁，请 {retry} 秒后再试",
            headers={"Retry-After": str(retry)},
        )

    async with db_manager.session() as session:
        user = (
            await session.execute(select(UserModel).where(UserModel.username == username))
        ).scalar_one_or_none()
        if user is None or not verify_password(body.password, user.password_hash):
            auth_rate_limiter.hit(acct_key, window)
            auth_rate_limiter.hit(user_key, window)
            auth_rate_limiter.hit(ip_key, window)
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        if not user.is_active:
            auth_rate_limiter.hit(acct_key, window)
            auth_rate_limiter.hit(user_key, window)
            auth_rate_limiter.hit(ip_key, window)
            raise HTTPException(status_code=403, detail="该账号已被管理员禁用")

    auth_rate_limiter.reset(acct_key)
    auth_rate_limiter.reset(user_key)

    token = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        display_name=user.display_name or user.username,
        settings=settings,
        token_version=int(getattr(user, "token_version", 1) or 1),
    )
    return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}


@auth_router.get("/me")
async def get_me(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return the authenticated user's profile."""
    return current_user.model_dump()


class UserPreferencesPayload(BaseModel):
    """Per-user analysis preferences automatically injected into prompts."""

    default_time_range: str = Field(default="", max_length=64)
    default_unit: str = Field(default="", max_length=32)
    concise_mode: bool = False
    max_bullets: int | None = Field(default=None, ge=1, le=20)
    preferred_dimensions: list[str] = Field(default_factory=list, max_length=12)
    custom_instructions: str = Field(default="", max_length=800)


@auth_router.get("/preferences")
async def get_user_preferences(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Fetch the authenticated user's persisted analysis preferences."""
    async with db_manager.session() as session:
        user = await session.get(UserModel, current_user.id)
        raw = dict(getattr(user, "preferences_json", None) or {}) if user is not None else {}
    return UserPreferencesPayload(**raw).model_dump()


@auth_router.put("/preferences")
async def update_user_preferences(
    body: UserPreferencesPayload,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Save the authenticated user's analysis preferences."""
    cleaned = body.model_dump()
    cleaned["preferred_dimensions"] = [
        str(d).strip() for d in cleaned.get("preferred_dimensions", []) if str(d).strip()
    ][:12]
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, current_user.id)
            if user is None:
                raise HTTPException(status_code=404, detail="账号不存在")
            user.preferences_json = cleaned
    return cleaned


@auth_router.put("/password")
async def change_password(
    body: ChangePasswordRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, str]:
    """Allow an authenticated user to change their own password and revoke old JWTs."""
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, current_user.id)
            if user is None:
                raise HTTPException(status_code=404, detail="账号不存在")
            if not verify_password(body.old_password, user.password_hash):
                raise HTTPException(status_code=400, detail="原密码不正确")
            user.password_hash = hash_password(body.new_password)
            next_tv = int(getattr(user, "token_version", 1) or 1) + 1
            user.token_version = next_tv
            new_token = create_access_token(
                user_id=user.id,
                username=user.username,
                role=user.role,
                display_name=user.display_name or user.username,
                settings=settings,
                token_version=next_tv,
            )
    return {"status": "ok", "access_token": new_token}


@auth_router.post("/logout")
async def logout_user(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, str]:
    """Revoke the current Bearer token's jti until its natural expiration."""
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        try:
            payload = decode_access_token(token, settings)
            jti = str(payload.get("jti") or "")
            exp = payload.get("exp")
            if jti and isinstance(exp, (int, float)):
                token_blacklist.revoke(jti, exp)
        except ValueError:
            pass
    return {"status": "ok"}


@auth_router.post("/refresh")
async def refresh_token(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Rotate the authenticated user's JWT, revoking the old jti and issuing a fresh token."""
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        old_token = auth_header[7:].strip()
        try:
            old_payload = decode_access_token(old_token, settings)
            old_jti = str(old_payload.get("jti") or "")
            old_exp = old_payload.get("exp")
            if old_jti and isinstance(old_exp, (int, float)):
                token_blacklist.revoke(old_jti, old_exp)
        except ValueError:
            pass

    async with db_manager.session() as session:
        user = await session.get(UserModel, current_user.id)
        if user is None or not user.is_active:
            raise HTTPException(status_code=401, detail="账号不存在或已被禁用")
        token_version = int(getattr(user, "token_version", 1) or 1)
        new_token = create_access_token(
            user_id=user.id,
            username=user.username,
            role=user.role,
            display_name=user.display_name or user.username,
            settings=settings,
            token_version=token_version,
        )
        return {"access_token": new_token, "token_type": "bearer", "user": _user_dict(user)}
