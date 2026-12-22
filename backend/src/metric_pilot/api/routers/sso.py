"""Enterprise OIDC / OAuth2 SSO login endpoints with stateless HMAC-signed state."""

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Annotated, Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from metric_pilot.api.dependencies import get_app_settings, get_db_manager
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import DepartmentModel, UserDepartmentModel, UserModel
from metric_pilot.security.auth import create_access_token, hash_password

sso_router = APIRouter(prefix="/api/auth/sso", tags=["sso"])


def _state_secret(settings: Settings) -> bytes:
    seed = f"metricpilot-sso:{settings.jwt_secret_key or settings.app_secret_key or 'dev-secret'}"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def _create_sso_state(settings: Settings, *, ttl_seconds: int = 300) -> str:
    payload = {"n": secrets.token_hex(12), "exp": int(time.time()) + ttl_seconds}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    sig = hmac.new(_state_secret(settings), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_sso_state(state: str, settings: Settings) -> bool:
    if not state or "." not in state:
        return False
    b64, sig = state.split(".", 1)
    expected = hmac.new(_state_secret(settings), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        padding = "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode((b64 + padding).encode("ascii")).decode("utf-8"))
        return int(payload.get("exp", 0)) > int(time.time())
    except Exception:
        return False


def _is_oidc_configured(settings: Settings) -> bool:
    return bool(
        settings.sso_oidc_enabled
        and settings.sso_oidc_client_id.strip()
        and settings.sso_oidc_authorize_url.strip()
        and settings.sso_oidc_token_url.strip()
        and settings.sso_oidc_userinfo_url.strip()
        and settings.sso_oidc_redirect_uri.strip()
    )


@sso_router.get("/providers")
async def list_sso_providers(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> list[dict[str, str]]:
    """Return enabled enterprise SSO login providers for AuthScreen."""
    if not _is_oidc_configured(settings):
        return []
    return [
        {
            "id": "oidc",
            "name": (settings.sso_oidc_provider_name or "企业 SSO").strip(),
            "login_url": "/api/auth/sso/login",
        }
    ]


@sso_router.get("/login")
async def sso_login_redirect(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RedirectResponse:
    """Redirect browser to the configured OIDC authorization endpoint."""
    if not _is_oidc_configured(settings):
        raise HTTPException(status_code=404, detail="企业 SSO 登录未启用或配置不完整")
    state = _create_sso_state(settings)
    params = {
        "response_type": "code",
        "client_id": settings.sso_oidc_client_id.strip(),
        "redirect_uri": settings.sso_oidc_redirect_uri.strip(),
        "scope": (settings.sso_oidc_scope or "openid profile email").strip(),
        "state": state,
    }
    sep = "&" if "?" in settings.sso_oidc_authorize_url else "?"
    target = f"{settings.sso_oidc_authorize_url.strip()}{sep}{urlencode(params)}"
    return RedirectResponse(url=target, status_code=302)


async def _exchange_code_and_fetch_userinfo(
    code: str, settings: Settings, *, http_client: httpx.AsyncClient | None = None
) -> dict[str, Any]:
    token_data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.sso_oidc_redirect_uri.strip(),
        "client_id": settings.sso_oidc_client_id.strip(),
        "client_secret": settings.sso_oidc_client_secret.strip(),
    }

    async def _do_calls(client: httpx.AsyncClient) -> dict[str, Any]:
        tok_resp = await client.post(
            settings.sso_oidc_token_url.strip(),
            data=token_data,
            headers={"Accept": "application/json"},
        )
        if tok_resp.status_code >= 400:
            raise RuntimeError(f"SSO 令牌交换失败 (HTTP {tok_resp.status_code})")
        tok_json = tok_resp.json()
        access_token = str(tok_json.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("SSO 响应缺少 access_token")
        info_resp = await client.get(
            settings.sso_oidc_userinfo_url.strip(),
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
        if info_resp.status_code >= 400:
            raise RuntimeError(f"拉取 SSO 用户信息失败 (HTTP {info_resp.status_code})")
        data = info_resp.json()
        if not isinstance(data, dict) or not data.get("sub"):
            raise RuntimeError("SSO 用户信息缺少唯一标识 sub")
        return data

    if http_client is not None:
        return await _do_calls(http_client)
    async with httpx.AsyncClient(timeout=15.0) as client:
        return await _do_calls(client)


@sso_router.get("/callback")
async def sso_callback(
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)] = ...,  # type: ignore[assignment]
    settings: Annotated[Settings, Depends(get_app_settings)] = ...,  # type: ignore[assignment]
) -> RedirectResponse:
    """Verify OIDC callback, provision/sync user & department, and redirect with JWT fragment."""
    if not _is_oidc_configured(settings):
        raise HTTPException(status_code=404, detail="企业 SSO 登录未启用")
    if not _verify_sso_state(state, settings):
        raise HTTPException(status_code=400, detail="SSO 状态校验失败或已过期，请重新发起登录")

    try:
        userinfo = await _exchange_code_and_fetch_userinfo(code, settings)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    sub = str(userinfo.get("sub") or "").strip()
    raw_username = str(
        userinfo.get("preferred_username")
        or userinfo.get("email")
        or f"sso_{sub[:16]}"
    ).strip()
    if "@" in raw_username:
        raw_username = raw_username.split("@", 1)[0]
    username = raw_username[:32] or f"sso_{sub[:12]}"
    display_name = str(userinfo.get("name") or userinfo.get("nickname") or username).strip()[:64]
    dept_name = str(userinfo.get("department") or "").strip()

    async with db_manager.session() as session:
        async with session.begin():
            user = (
                await session.execute(
                    select(UserModel).where(
                        UserModel.sso_provider == "oidc",
                        UserModel.sso_subject == sub,
                    )
                )
            ).scalar_one_or_none()

            if user is None:
                candidate = username
                existing_name = (
                    await session.execute(select(UserModel).where(UserModel.username == candidate))
                ).scalar_one_or_none()
                if existing_name is not None:
                    candidate = f"{username[:24]}_{sub[:6]}"
                user = UserModel(
                    id=f"user_{uuid.uuid4().hex[:12]}",
                    username=candidate,
                    display_name=display_name,
                    password_hash=hash_password(secrets.token_urlsafe(32)),
                    role="user",
                    is_active=True,
                    token_version=1,
                    sso_provider="oidc",
                    sso_subject=sub,
                )
                session.add(user)
                await session.flush()
            else:
                if not user.is_active:
                    raise HTTPException(status_code=403, detail="该企业账号已被管理员禁用")
                if display_name and user.display_name != display_name:
                    user.display_name = display_name

            if dept_name:
                dept = (
                    await session.execute(
                        select(DepartmentModel).where(DepartmentModel.name == dept_name)
                    )
                ).scalar_one_or_none()
                if dept is not None:
                    link = await session.get(UserDepartmentModel, (user.id, dept.id))
                    if link is None:
                        session.add(UserDepartmentModel(user_id=user.id, department_id=dept.id))

        jwt_token = create_access_token(
            user_id=user.id,
            username=user.username,
            role=user.role,
            display_name=user.display_name or user.username,
            settings=settings,
            token_version=int(getattr(user, "token_version", 1) or 1),
        )

    frontend_url = (settings.sso_frontend_redirect_url or "http://localhost:5173/").strip()
    base_url = frontend_url.split("#", 1)[0]
    return RedirectResponse(url=f"{base_url}#sso_token={jwt_token}", status_code=302)
