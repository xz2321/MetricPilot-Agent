"""Shared login helper for MetricPilot evaluation scripts."""

import httpx

from metric_pilot.config.settings import get_settings


async def fetch_auth_headers(
    base_url: str,
    *,
    username: str | None = None,
    password: str | None = None,
) -> dict[str, str]:
    """Authenticate against /api/auth/login and return a Bearer Authorization header."""
    settings = get_settings()
    user = (username or settings.default_admin_username or "admin").strip()
    pwd = password if password is not None else (settings.default_admin_password or "admin123456")
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        resp = await client.post(
            "/api/auth/login",
            json={"username": user, "password": pwd},
        )
        resp.raise_for_status()
        data = resp.json()
        token = str(data.get("access_token") or "")
        if not token:
            raise RuntimeError("登录响应缺少 access_token")
        return {"Authorization": f"Bearer {token}"}
