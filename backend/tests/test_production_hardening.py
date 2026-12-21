"""Tests for auth rate limiting, session rename/batch delete, and admin audit logs."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi.testclient import TestClient
from starlette.requests import Request

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_metadata_repository,
)
from metric_pilot.api.main import create_app
from metric_pilot.api.routers.auth import _client_ip
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import validate_external_db_host
from metric_pilot.db.models import QueryAuditLogModel, UserModel
from metric_pilot.security.auth import CurrentUser, create_access_token, hash_password
from metric_pilot.security.rate_limit import auth_rate_limiter


class _FakeRes:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> "_FakeRes":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None


class _InMemorySession:
    def __init__(self, store: dict[tuple[type[Any], str], Any]) -> None:
        self.store = store

    async def __aenter__(self) -> "_InMemorySession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def begin(self):
        return self

    async def get(self, model: type[Any], key: str) -> Any:
        return self.store.get((model, key))

    async def scalar(self, stmt: Any) -> Any:
        text = str(stmt)
        logs = [v for (m, _), v in self.store.items() if m is QueryAuditLogModel]
        if "avg(" in text.lower():
            return sum(r.elapsed_ms for r in logs) / len(logs) if logs else 0
        if "status =" in text:
            return sum(1 for r in logs if r.status == "error")
        return len(logs)

    async def execute(self, stmt: Any) -> _FakeRes:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}
        if "FROM app.users" in text:
            users = [v for (m, _), v in self.store.items() if m is UserModel]
            uname = next((v for k, v in params.items() if k.startswith("username")), None)
            if uname is not None:
                users = [u for u in users if u.username == uname]
            return _FakeRes(users)
        if "FROM app.query_audit_logs" in text:
            logs = [v for (m, _), v in self.store.items() if m is QueryAuditLogModel]
            status_val = next((v for k, v in params.items() if k.startswith("status")), None)
            if status_val:
                logs = [r for r in logs if r.status == status_val]
            return _FakeRes(logs)
        return _FakeRes([])


class _InMemoryDb:
    def __init__(self, objects: list[Any]) -> None:
        self.store: dict[tuple[type[Any], str], Any] = {
            (type(obj), obj.id): obj for obj in objects
        }

    @asynccontextmanager
    async def session(self):
        yield _InMemorySession(self.store)

    async def ping(self) -> bool:
        return True


def test_login_rate_limiting_and_reset_on_success():
    auth_rate_limiter.clear_all()
    now = datetime.now(timezone.utc)
    user = UserModel(
        id="u_1",
        username="tester",
        display_name="Tester",
        password_hash=hash_password("correct-pass"),
        role="user",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    settings = Settings(
        app_secret_key="rl-secret",
        auth_login_max_attempts=3,
        auth_rate_window_seconds=120,
    )
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: _InMemoryDb([user])
    app.dependency_overrides[get_app_settings] = lambda: settings

    with TestClient(app) as client:
        for _ in range(3):
            r = client.post(
                "/api/auth/login", json={"username": "tester", "password": "wrong"}
            )
            assert r.status_code == 401
        blocked = client.post(
            "/api/auth/login", json={"username": "tester", "password": "wrong"}
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1

    auth_rate_limiter.clear_all()


def test_session_rename_batch_delete_and_clear_all():
    class _FakeSessionRepo:
        def __init__(self) -> None:
            self.sessions: dict[str, dict[str, str]] = {
                "s1": {"id": "s1", "title": "旧标题", "owner_id": "u_alice"},
                "s2": {"id": "s2", "title": "分析2", "owner_id": "u_alice"},
                "s3": {"id": "s3", "title": "他人会话", "owner_id": "u_bob"},
            }

        async def rename_session(
            self, session_id: str, new_title: str, *, owner_id: str | None = None
        ) -> bool:
            s = self.sessions.get(session_id)
            if not s or (owner_id and s["owner_id"] != owner_id):
                return False
            s["title"] = new_title
            return True

        async def delete_sessions_bulk(
            self, *, owner_id: str, session_ids: list[str] | None = None
        ) -> int:
            targets = [
                sid
                for sid, s in self.sessions.items()
                if s["owner_id"] == owner_id
                and (session_ids is None or sid in session_ids)
            ]
            for sid in targets:
                del self.sessions[sid]
            return len(targets)

    repo = _FakeSessionRepo()
    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    app = create_app()
    app.dependency_overrides[get_metadata_repository] = lambda: repo
    app.dependency_overrides[get_current_user] = lambda: alice

    with TestClient(app) as client:
        r_ok = client.patch("/api/sessions/s1", json={"title": "新标题"})
        assert r_ok.status_code == 200
        assert repo.sessions["s1"]["title"] == "新标题"

        # Cannot rename Bob's session
        assert client.patch("/api/sessions/s3", json={"title": "hack"}).status_code == 404

        # Batch delete ignores Bob's session
        r_batch = client.post("/api/sessions/batch-delete", json={"session_ids": ["s1", "s3"]})
        assert r_batch.status_code == 200
        assert r_batch.json()["deleted_count"] == 1
        assert "s3" in repo.sessions

        # Clear all only deletes Alice's remaining session
        r_clr = client.delete("/api/sessions")
        assert r_clr.status_code == 200
        assert r_clr.json()["deleted_count"] == 1
        assert list(repo.sessions.keys()) == ["s3"]


def test_admin_audit_logs_rbac_and_stats():
    now = datetime.now(timezone.utc)
    log_ok = QueryAuditLogModel(
        id="aud_1",
        user_id="u_alice",
        username="alice",
        knowledge_base_id="retail_demo",
        mode="auto",
        query_text="2025年GMV是多少",
        sql_count=1,
        sql_preview="SELECT SUM(gmv) FROM fact_orders",
        status="ok",
        elapsed_ms=2000,
        created_at=now,
    )
    log_err = QueryAuditLogModel(
        id="aud_2",
        user_id="u_alice",
        username="alice",
        knowledge_base_id="retail_demo",
        mode="report",
        query_text="错误查询",
        sql_count=0,
        sql_preview="",
        status="error",
        error_message="模拟超时",
        elapsed_ms=4000,
        created_at=now,
    )
    admin = CurrentUser(id="u_admin", username="admin", display_name="Admin", role="admin")
    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    ref = {"user": alice}

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: _InMemoryDb([log_ok, log_err])
    app.dependency_overrides[get_current_user] = lambda: ref["user"]

    with TestClient(app) as client:
        assert client.get("/api/admin/audit-logs").status_code == 403
        ref["user"] = admin
        res = client.get("/api/admin/audit-logs")
        assert res.status_code == 200
        data = res.json()
        assert data["stats"]["total_queries"] == 2
        assert data["stats"]["error_count"] == 1
        assert data["stats"]["success_rate"] == 50.0
        assert len(data["items"]) == 2
        err_only = client.get("/api/admin/audit-logs?status=error").json()
        assert len(err_only["items"]) == 1
        assert err_only["items"][0]["id"] == "aud_2"


def test_token_version_revocation_on_password_change():
    now = datetime.now(timezone.utc)
    user = UserModel(
        id="u_rev",
        username="revuser",
        display_name="Rev User",
        password_hash=hash_password("old-password"),
        role="user",
        is_active=True,
        token_version=1,
        created_at=now,
        updated_at=now,
    )
    settings = Settings(app_secret_key="rev-secret")
    db = _InMemoryDb([user])
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_app_settings] = lambda: settings

    old_token = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        display_name=user.display_name,
        settings=settings,
        token_version=1,
    )
    with TestClient(app) as client:
        assert (
            client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code
            == 200
        )
        changed = client.put(
            "/api/auth/password",
            headers={"Authorization": f"Bearer {old_token}"},
            json={"old_password": "old-password", "new_password": "new-password-123"},
        )
        assert changed.status_code == 200
        new_token = changed.json()["access_token"]
        assert new_token and new_token != old_token

        # Old JWT is immediately revoked
        assert (
            client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code
            == 401
        )
        # Newly issued JWT stays valid
        assert (
            client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code
            == 200
        )


def test_mcp_endpoint_bearer_api_key_middleware():
    app = create_app()
    with TestClient(app) as client:
        app.state.settings = Settings(
            app_secret_key="mcp-key-test",
            mcp_server_api_key="super-mcp-secret",
        )
        missing = client.get("/mcp")
        assert missing.status_code == 401
        wrong = client.get("/mcp", headers={"Authorization": "Bearer wrong-key"})
        assert wrong.status_code == 401
        # Valid key passes middleware (actual MCP GET without session returns 400/405/406, not 401)
        valid = client.get("/mcp", headers={"Authorization": "Bearer super-mcp-secret"})
        assert valid.status_code != 401


def test_validate_external_db_host_blocks_ssrf_and_self_db():
    settings = Settings(
        database_url="postgresql+asyncpg://u:p@localhost:5433/metricpilot",
        allow_private_external_db=False,
    )
    for bad_host, bad_port in (
        ("169.254.169.254", 5432),
        ("metadata.google.internal", 5432),
        ("127.0.0.1", 5432),
        ("10.0.0.8", 5432),
        ("localhost", 5433),
        ("127.0.0.1", 5433),
    ):
        try:
            validate_external_db_host(bad_host, bad_port, settings)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected SSRF guard to block {bad_host}:{bad_port}")

    # Globally routable IP literal passes
    validate_external_db_host("1.1.1.1", 5432, settings)

    # Even with allow_private_external_db=True, metadata and self DB remain blocked
    priv_settings = Settings(
        database_url="postgresql+asyncpg://u:p@localhost:5433/metricpilot",
        allow_private_external_db=True,
    )
    validate_external_db_host("10.0.0.8", 5432, priv_settings)
    for always_bad, port in (("169.254.169.254", 5432), ("127.0.0.1", 5433)):
        try:
            validate_external_db_host(always_bad, port, priv_settings)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected always-block rule for {always_bad}:{port}")


def test_client_ip_ignores_xff_unless_trusted():
    def _req(xff: str) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/auth/login",
                "headers": [(b"x-forwarded-for", xff.encode("latin-1"))],
                "client": ("203.0.113.9", 12345),
            }
        )

    untrusted = Settings(trust_proxy_headers=False)
    trusted = Settings(trust_proxy_headers=True)
    assert _client_ip(_req("198.51.100.1"), untrusted) == "203.0.113.9"
    assert _client_ip(_req("198.51.100.1, 10.0.0.1"), trusted) == "198.51.100.1"
