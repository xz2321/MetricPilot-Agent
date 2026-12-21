"""Tests for encrypted multi-user MCP server management and multi-server ReAct routing."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from metric_pilot.agents.mcp_agent import run_mcp_react_agent
from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_mcp_client,
)
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import McpServerModel, UserModel
from metric_pilot.mcp.client import McpServerConfig, McpToolDef
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box


class _FakeScalars:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> "_FakeScalars":
        return self

    def all(self) -> list[Any]:
        return list(self._items)


class _InMemoryMcpSession:
    def __init__(self, db: "_InMemoryMcpDb") -> None:
        self.db = db

    async def __aenter__(self) -> "_InMemoryMcpSession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def add(self, obj: Any) -> None:
        self.db.objects[(type(obj), obj.id)] = obj

    async def delete(self, obj: Any) -> None:
        self.db.objects.pop((type(obj), obj.id), None)

    async def commit(self) -> None:
        return None

    async def get(self, model: type[Any], obj_id: str) -> Any:
        return self.db.objects.get((model, obj_id))

    async def execute(self, stmt: Any) -> _FakeScalars:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}

        def _has_param(prefix: str) -> bool:
            return any(k == prefix or k.startswith(f"{prefix}_") for k in params)

        def _param(prefix: str) -> Any:
            for k, v in params.items():
                if k == prefix or k.startswith(f"{prefix}_"):
                    return v
            return None

        if "FROM app.users" in text:
            users = [v for (m, _), v in self.db.objects.items() if m is UserModel]
            if _has_param("id"):
                val = _param("id")
                if isinstance(val, (list, tuple, set)):
                    users = [u for u in users if u.id in val]
                else:
                    users = [u for u in users if u.id == val]
            return _FakeScalars(users)

        if "FROM app.mcp_servers" in text:
            rows = [v for (m, _), v in self.db.objects.items() if m is McpServerModel]
            if _has_param("visibility") and _has_param("owner_id"):
                vis = _param("visibility")
                oid = _param("owner_id")
                rows = [r for r in rows if r.visibility == vis or r.owner_id == oid]
            if _has_param("id"):
                val = _param("id")
                if isinstance(val, (list, tuple, set)):
                    rows = [r for r in rows if r.id in val]
                else:
                    rows = [r for r in rows if r.id == val]
            return _FakeScalars(rows)

        return _FakeScalars([])


class _InMemoryMcpDb:
    def __init__(self) -> None:
        now = datetime.now(timezone.utc)
        self.objects: dict[tuple[type[Any], str], Any] = {
            (UserModel, "user_admin"): UserModel(
                id="user_admin",
                username="admin",
                display_name="系统管理员",
                password_hash="x",
                role="admin",
                is_active=True,
                created_at=now,
                updated_at=now,
            ),
            (UserModel, "user_alice"): UserModel(
                id="user_alice",
                username="alice",
                display_name="爱丽丝",
                password_hash="x",
                role="user",
                is_active=True,
                created_at=now,
                updated_at=now,
            ),
        }

    @asynccontextmanager
    async def session(self):
        yield _InMemoryMcpSession(self)

    async def ping(self) -> bool:
        return True


class _FakeMcpClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any], str | None]] = []

    async def list_tools(self, config: McpServerConfig) -> list[McpToolDef]:
        if "srv-a" in config.url:
            return [
                McpToolDef(name="ping", description="A ping"),
                McpToolDef(name="get_events", description="Campaign calendar"),
            ]
        return [
            McpToolDef(name="ping", description="B ping"),
            McpToolDef(name="blocked_tool", description="Should stay hidden"),
        ]

    async def call_tool(
        self, config: McpServerConfig, tool_name: str, arguments: dict[str, Any]
    ) -> tuple[str, bool]:
        self.calls.append((config.url, tool_name, arguments, config.token))
        return f"ok:{config.name}:{tool_name}", False


class _ScriptedLlm:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    async def ainvoke(self, messages: Any) -> AIMessage:
        self.prompts.append(str(messages))
        return AIMessage(content=self._responses.pop(0))


def test_build_secret_box_supports_arbitrary_and_fernet_keys():
    box1 = build_secret_box("arbitrary-dev-secret-string")
    ct1 = box1.encrypt("sk-test-token-123")
    assert ct1 != "sk-test-token-123"
    assert box1.decrypt(ct1) == "sk-test-token-123"

    fernet_key = Fernet.generate_key().decode("utf-8")
    box2 = build_secret_box(fernet_key)
    ct2 = box2.encrypt("bearer-xyz")
    assert box2.decrypt(ct2) == "bearer-xyz"


def test_mcp_server_crud_isolation_and_token_redaction(monkeypatch):
    import metric_pilot.api.routers.mcp as mcp_router_mod

    orig_validate = mcp_router_mod.validate_mcp_url

    def _safe_test_validate(url: str) -> str:
        if url.startswith("https://srv-") and ".example.com/" in url:
            return url
        return orig_validate(url)

    monkeypatch.setattr(mcp_router_mod, "validate_mcp_url", _safe_test_validate)

    settings = Settings(app_secret_key="mcp-test-secret")
    fake_db = _InMemoryMcpDb()
    fake_mcp = _FakeMcpClient()
    admin = CurrentUser(id="user_admin", username="admin", display_name="系统管理员", role="admin")
    alice = CurrentUser(id="user_alice", username="alice", display_name="爱丽丝", role="user")
    current_ref = {"user": admin}

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: fake_db
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_mcp_client] = lambda: fake_mcp
    app.dependency_overrides[get_current_user] = lambda: current_ref["user"]

    with TestClient(app) as client:
        # SSRF guard rejects metadata endpoint
        bad = client.post(
            "/api/mcp/servers",
            json={"name": "Bad", "url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert bad.status_code == 400

        # Admin creates public server with secret token
        resp_pub = client.post(
            "/api/mcp/servers",
            json={
                "name": "公共活动库",
                "url": "https://srv-a.example.com/mcp",
                "token": "top-secret-token",
                "visibility": "public",
                "enabled_tools": ["get_events"],
            },
        )
        assert resp_pub.status_code == 201
        pub_data = resp_pub.json()
        assert pub_data["has_token"] is True
        assert "top-secret-token" not in json.dumps(pub_data)
        assert "token_encrypted" not in pub_data
        pub_id = pub_data["id"]

        # Admin rediscover uses stored encrypted token & intersects enabled tools
        redisc = client.post(f"/api/mcp/servers/{pub_id}/discover")
        assert redisc.status_code == 200
        assert len(redisc.json()["discovered_tools"]) == 2
        assert redisc.json()["enabled_tools"] == ["get_events"]

        # Normal user cannot create public server
        current_ref["user"] = alice
        denied_pub = client.post(
            "/api/mcp/servers",
            json={
                "name": "越权公共库",
                "url": "https://srv-b.example.com/mcp",
                "visibility": "public",
            },
        )
        assert denied_pub.status_code == 403

        # Normal user creates own private server & sees public (read-only) + own (editable)
        resp_priv = client.post(
            "/api/mcp/servers",
            json={
                "name": "爱丽丝私有库",
                "url": "https://srv-b.example.com/mcp",
                "visibility": "private",
                "enabled_tools": ["ping"],
            },
        )
        assert resp_priv.status_code == 201
        priv_id = resp_priv.json()["id"]

        alice_list = client.get("/api/mcp/servers").json()
        by_id = {s["id"]: s for s in alice_list}
        assert by_id[pub_id]["can_edit"] is False
        assert by_id[pub_id]["has_token"] is True
        assert by_id[priv_id]["can_edit"] is True

        # Normal user cannot edit, rediscover, or delete admin's public server
        assert (
            client.patch(f"/api/mcp/servers/{pub_id}", json={"is_enabled": False}).status_code
            == 403
        )
        assert client.post(f"/api/mcp/servers/{pub_id}/discover").status_code == 403
        assert client.delete(f"/api/mcp/servers/{pub_id}").status_code == 403

        # Normal user cannot flip own private server to public
        assert (
            client.patch(f"/api/mcp/servers/{priv_id}", json={"visibility": "public"}).status_code
            == 403
        )

        # Admin can disable & delete
        current_ref["user"] = admin
        assert (
            client.patch(f"/api/mcp/servers/{pub_id}", json={"is_enabled": False}).status_code
            == 200
        )
        assert client.delete(f"/api/mcp/servers/{pub_id}").status_code == 200


async def test_multi_server_react_agent_routes_and_disambiguates_tools():
    client = _FakeMcpClient()
    cfg_a = McpServerConfig(
        id="srvA",
        name="服务A",
        url="https://srv-a.example.com/mcp",
        token="tok-a",
        enabled_tools=["ping", "get_events"],
    )
    cfg_b = McpServerConfig(
        id="srvB",
        name="服务B",
        url="https://srv-b.example.com/mcp",
        token="tok-b",
        enabled_tools=["ping"],
    )
    llm = _ScriptedLlm(
        [
            json.dumps(
                {
                    "thought": "分别调用两个服务并尝试越权工具",
                    "action": "call_tools",
                    "tool_calls": [
                        {"name": "srvA__ping", "args": {}},
                        {"name": "srvB__ping", "args": {}},
                        {"name": "get_events", "args": {"month": "2025-03"}},
                        {"name": "blocked_tool", "args": {}},
                    ],
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {"thought": "完成", "action": "final", "answer": "双服务查询成功"},
                ensure_ascii=False,
            ),
        ]
    )

    result = await run_mcp_react_agent("检查双服务与活动", [cfg_a, cfg_b], llm, client)
    assert result["summary"] == "双服务查询成功"
    assert len(client.calls) == 3
    assert client.calls[0] == ("https://srv-a.example.com/mcp", "ping", {}, "tok-a")
    assert client.calls[1] == ("https://srv-b.example.com/mcp", "ping", {}, "tok-b")
    assert client.calls[2] == (
        "https://srv-a.example.com/mcp",
        "get_events",
        {"month": "2025-03"},
        "tok-a",
    )
    assert result["tool_trace"][3]["is_error"] is True


async def test_resolve_user_mcp_configs_intersects_tool_overrides():
    from metric_pilot.api.routers.mcp import resolve_user_mcp_configs
    from metric_pilot.security.crypto import build_secret_box

    settings = Settings(app_secret_key="override-test-secret")
    fake_db = _InMemoryMcpDb()
    now = datetime.now(timezone.utc)
    fake_db.objects[(McpServerModel, "mcp_pub")] = McpServerModel(
        id="mcp_pub",
        name="公共测试服务",
        description="",
        url="https://srv-a.example.com/mcp",
        token_encrypted=build_secret_box(settings.app_secret_key).encrypt("tok-pub"),
        discovered_tools_json=[],
        enabled_tools_json=["list_knowledge_bases", "query_data"],
        is_enabled=True,
        owner_id="user_admin",
        visibility="public",
        created_at=now,
        updated_at=now,
    )
    alice = CurrentUser(id="user_alice", username="alice", display_name="爱丽丝", role="user")

    # Selecting 1 allowed tool + 1 disallowed tool -> only the allowed selected tool passes
    cfgs = await resolve_user_mcp_configs(
        fake_db,
        settings,
        alice,
        ["mcp_pub"],
        tool_overrides={"mcp_pub": ["query_data", "admin_secret_tool"]},
    )
    assert len(cfgs) == 1
    assert cfgs[0].enabled_tools == ["query_data"]
    assert cfgs[0].token == "tok-pub"

    # Empty or disallowed-only override skips the server
    cfgs_empty = await resolve_user_mcp_configs(
        fake_db,
        settings,
        alice,
        ["mcp_pub"],
        tool_overrides={"mcp_pub": ["admin_secret_tool"]},
    )
    assert cfgs_empty == []
