"""Tests for token-level JSON streaming, online LLM configs, and ClickHouse/MSSQL connectors."""

import json
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from metric_pilot.agents.llm_runtime import mask_api_key
from metric_pilot.agents.orchestrator import (
    _extract_chunk_text,
    _JsonFieldStreamExtractor,
    synthesize_node,
)
from metric_pilot.api.dependencies import get_app_settings, get_current_user, get_db_manager
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import ExternalDbConfig, build_sqlalchemy_uri
from metric_pilot.datasources.olap_and_mssql import ClickHouseHttpExecutor, MssqlTdsExecutor
from metric_pilot.db.models import AdminAuditLogModel, LlmConfigModel
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.sql_guard import SqlGuardError, validate_and_rewrite_sql


def test_json_field_stream_extractor_handles_chunks_escapes_and_stops_at_end():
    payload = (
        '{"answer": "第一行\\n包含\\"引号\\"与\\u4e2d\\u6587内容\\t结束",'
        ' "follow_up_suggestions": ["问题1", "问题2"]}'
    )
    extractor = _JsonFieldStreamExtractor("answer")
    chunks = [payload[i : i + 3] for i in range(0, len(payload), 3)]
    streamed = "".join(extractor.feed(c) for c in chunks)
    assert streamed == '第一行\n包含"引号"与中文内容\t结束'
    # Subsequent chunks after closing quote must emit nothing
    assert extractor.feed(', "extra": "ignored"}') == ""


def test_json_field_stream_extractor_splits_across_key_and_unicode_escape():
    ext = _JsonFieldStreamExtractor("answer")
    parts = ['{"ans', 'wer"', ' : ', '"hi \\u4e', '2d\\u6587!"', ', "follow_up_suggestions": []}']
    out = "".join(ext.feed(p) for p in parts)
    assert out == "hi 中文!"


def test_json_field_stream_extractor_non_string_value_returns_empty():
    ext = _JsonFieldStreamExtractor("answer")
    assert ext.feed('{"answer": null, "follow_up_suggestions": []}') == ""


def test_mask_api_key():
    assert mask_api_key("") == ""
    assert mask_api_key("short") == "*****"
    assert mask_api_key("sk-1234567890abcdef") == "sk-1***cdef"


class _FakeScalars:
    def __init__(self, items):
        self._items = list(items)

    def all(self):
        return list(self._items)


class _FakeResult:
    def __init__(self, items):
        self._items = list(items)

    def scalars(self):
        return _FakeScalars(self._items)


class _LlmFakeSession:
    def __init__(self, store: dict[str, LlmConfigModel]):
        self.store = store
        self.audits: list[AdminAuditLogModel] = []

    async def get(self, model, pk):
        if model is LlmConfigModel:
            return self.store.get(pk)
        return None

    async def execute(self, stmt):
        stmt_str = str(stmt)
        if stmt_str.lstrip().upper().startswith("UPDATE"):
            # Handle tier exclusivity update in create/patch
            params = stmt.compile().params
            tier_val = params.get("tier_1", params.get("tier"))
            exclude_id = params.get("id_1")
            for cfg_id, row in self.store.items():
                if row.tier == tier_val and (exclude_id is None or cfg_id != exclude_id):
                    row.is_active = False
            return _FakeResult([])
        rows = sorted(
            self.store.values(),
            key=lambda r: (bool(r.is_active), r.updated_at or datetime.min.replace(tzinfo=timezone.utc)),
            reverse=True,
        )
        return _FakeResult(rows)

    def add(self, obj):
        if isinstance(obj, LlmConfigModel):
            now = datetime.now(timezone.utc)
            obj.created_at = obj.created_at or now
            obj.updated_at = obj.updated_at or now
            self.store[obj.id] = obj
        elif isinstance(obj, AdminAuditLogModel):
            self.audits.append(obj)

    async def delete(self, obj):
        if isinstance(obj, LlmConfigModel):
            self.store.pop(obj.id, None)

    async def refresh(self, obj):
        return obj

    @asynccontextmanager
    async def begin(self):
        yield self


class _LlmFakeDbManager:
    def __init__(self, store: dict[str, LlmConfigModel]):
        self.store = store

    @asynccontextmanager
    async def session(self):
        yield _LlmFakeSession(self.store)


def test_admin_llm_configs_crud_exclusivity_and_probe():
    store: dict[str, LlmConfigModel] = {}
    db = _LlmFakeDbManager(store)
    settings = Settings(app_secret_key="test-secret-key-for-llm-configs")
    admin_user = CurrentUser(
        id="u_admin", username="admin", display_name="管理员", role="admin"
    )

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_current_user] = lambda: admin_user

    fake_client = MagicMock()
    fake_client.ainvoke = AsyncMock(return_value=SimpleNamespace(content="OK"))

    with (
        patch(
            "metric_pilot.api.routers.admin_llm.reload_runtime_llms",
            new=AsyncMock(return_value=None),
        ) as mock_reload,
        patch(
            "metric_pilot.api.routers.admin_llm.load_active_llm_pair",
            new=AsyncMock(
                return_value=(
                    None,
                    None,
                    {
                        "strong_model": "gpt-4o",
                        "strong_source": "db",
                        "strong_base_url": "https://api.example.com/v1",
                        "fast_model": "gpt-4o-mini",
                        "fast_source": "env",
                        "fast_base_url": "",
                    },
                )
            ),
        ),
        patch(
            "metric_pilot.api.routers.admin_llm.create_chat_model_from_config",
            return_value=fake_client,
        ),
    ):
        client = TestClient(app, raise_server_exceptions=True)

        # Create first active strong config
        r1 = client.post(
            "/api/admin/llm-configs",
            json={
                "name": "主模型A",
                "provider": "openai_compatible",
                "tier": "strong",
                "base_url": "https://api.example.com/v1",
                "model_name": "gpt-4o",
                "api_key": "sk-test-secret-1234",
                "temperature": 0.1,
                "timeout_seconds": 60,
                "is_active": True,
            },
        )
        assert r1.status_code == 201
        d1 = r1.json()
        assert d1["api_key_preview"] == "sk-t***1234"
        assert d1["is_active"] is True
        assert mock_reload.await_count == 1

        # Create second active strong config -> deactivates first
        r2 = client.post(
            "/api/admin/llm-configs",
            json={
                "name": "主模型B",
                "provider": "openai_compatible",
                "tier": "strong",
                "base_url": "https://api2.example.com/v1",
                "model_name": "deepseek-chat",
                "api_key": "sk-second-secret-9999",
                "temperature": 0.0,
                "timeout_seconds": 90,
                "is_active": True,
            },
        )
        assert r2.status_code == 201
        d2 = r2.json()
        assert store[d1["id"]].is_active is False
        assert store[d2["id"]].is_active is True

        # List returns masked preview & effective meta
        lst = client.get("/api/admin/llm-configs")
        assert lst.status_code == 200
        body = lst.json()
        assert body["effective"]["strong_model"] == "gpt-4o"
        assert len(body["items"]) == 2
        assert all("sk-test-secret-1234" not in str(item) for item in body["items"])

        # Probe endpoint (must NOT match /{cfg_id})
        probe = client.post(
            "/api/admin/llm-configs/test",
            json={
                "config_id": d2["id"],
                "base_url": "",
                "model_name": "",
                "api_key": "",
                "timeout_seconds": 15,
            },
        )
        assert probe.status_code == 200
        assert probe.json()["ok"] is True
        assert probe.json()["reply_preview"] == "OK"

        # Patch reactivates first
        p = client.patch(f"/api/admin/llm-configs/{d1['id']}", json={"is_active": True})
        assert p.status_code == 200
        assert store[d1["id"]].is_active is True
        assert store[d2["id"]].is_active is False

        # Delete second
        dl = client.delete(f"/api/admin/llm-configs/{d2['id']}")
        assert dl.status_code == 200
        assert d2["id"] not in store


def test_build_uris_for_clickhouse_and_mssql():
    ch_uri = build_sqlalchemy_uri(
        ExternalDbConfig(
            name="ch",
            dialect="clickhouse",
            host="ch.internal",
            port=8123,
            database="analytics",
            username="ro",
            password="p@ss",
        )
    )
    assert ch_uri == "clickhouse+http://ro:p%40ss@ch.internal:8123/analytics"

    ms_uri = build_sqlalchemy_uri(
        ExternalDbConfig(
            name="ms",
            dialect="mssql",
            host="sql.internal",
            port=1433,
            database="erp_dw",
            username="reader",
            password="pw:1",
        )
    )
    assert ms_uri == "mssql+pytds://reader:pw%3A1@sql.internal:1433/erp_dw"


def test_sql_guard_clickhouse_and_mssql():
    ok_ch = validate_and_rewrite_sql(
        "SELECT region, SUM(gmv) AS total FROM orders GROUP BY region",
        dialect="clickhouse",
        allowed_tables={"orders"},
        allowed_schema="default",
        max_rows=50,
    )
    assert "LIMIT" in ok_ch.sql.upper()

    with pytest.raises(SqlGuardError):
        validate_and_rewrite_sql(
            "SELECT * FROM url('http://169.254.169.254/latest/meta-data', 'CSV')",
            dialect="clickhouse",
            allowed_tables={"orders"},
            allowed_schema="default",
            max_rows=50,
        )

    ok_ms = validate_and_rewrite_sql(
        "SELECT TOP 10 region, gmv FROM orders ORDER BY gmv DESC",
        dialect="mssql",
        allowed_tables={"orders"},
        allowed_schema="dbo",
        max_rows=50,
    )
    assert "TOP" in ok_ms.sql.upper() or "FETCH" in ok_ms.sql.upper()

    with pytest.raises(SqlGuardError):
        validate_and_rewrite_sql(
            "SELECT xp_cmdshell('whoami') FROM orders",
            dialect="mssql",
            allowed_tables={"orders"},
            allowed_schema="dbo",
            max_rows=50,
        )

    with pytest.raises(SqlGuardError):
        validate_and_rewrite_sql(
            "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=x', 'SELECT 1')",
            dialect="mssql",
            allowed_tables={"orders"},
            allowed_schema="dbo",
            max_rows=50,
        )


@pytest.mark.asyncio
async def test_clickhouse_http_executor_mock_transport():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        assert request.url.params.get("readonly") == "1"
        body = request.content.decode("utf-8")
        if body.startswith("SELECT version()"):
            return httpx.Response(200, text="24.8.1.1\n")
        if "FROM system.tables" in body:
            return httpx.Response(
                200,
                text=json.dumps(
                    {
                        "meta": [{"name": "table_name"}, {"name": "table_type"}],
                        "data": [{"table_name": "events", "table_type": "BASE TABLE"}],
                    }
                ),
            )
        return httpx.Response(
            200,
            text=json.dumps(
                {
                    "meta": [{"name": "region"}, {"name": "cnt"}],
                    "data": [
                        {"region": "华东", "cnt": 10},
                        {"region": "华南", "cnt": 20},
                        {"region": "华北", "cnt": 30},
                    ],
                }
            ),
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        exec_ch = ClickHouseHttpExecutor(
            "clickhouse+http://ro:secret@ch.local:8123/analytics",
            schema_name="analytics",
            http_client=http_client,
        )
        ver = await exec_ch.test_connection()
        assert ver == {"ok": True, "version": "ClickHouse 24.8.1.1"}

        tables = await exec_ch.list_tables("analytics")
        assert tables == [{"name": "events", "table_type": "BASE TABLE"}]

        res = await exec_ch.execute(
            "SELECT region, count() AS cnt FROM events GROUP BY region",
            effective_limit=2,
            check_truncation=True,
        )
        assert res["columns"] == ["region", "cnt"]
        assert res["row_count"] == 2
        assert res["truncated"] is True
        assert captured[-1].headers.get("X-ClickHouse-User") == "ro"
        assert captured[-1].headers.get("X-ClickHouse-Key") == "secret"


@pytest.mark.asyncio
async def test_mssql_tds_executor_mocked_pytds():
    executed_sqls: list[str] = []

    class _FakeCursor:
        description = [("region",), ("gmv",)]

        def execute(self, sql, params=None):
            del params
            executed_sqls.append(sql)

        def fetchone(self):
            return ("Microsoft SQL Server 2022\nRTM",)

        def fetchmany(self, n):
            rows = [("华东", 100.5), ("华南", 200.0), ("华北", 300.0)]
            return rows[:n]

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def close(self):
            return None

    fake_pytds = SimpleNamespace(connect=lambda **kwargs: _FakeConn())
    with patch.dict(sys.modules, {"pytds": fake_pytds}):
        exec_ms = MssqlTdsExecutor(
            "mssql+pytds://reader:pw@sql.local:1433/erp_dw",
            schema_name="dbo",
        )
        ver = await exec_ms.test_connection()
        assert ver["ok"] is True
        assert "Microsoft SQL Server 2022" in ver["version"]

        await exec_ms.explain("SELECT TOP 5 * FROM orders")
        assert "SET PARSEONLY ON" in executed_sqls
        assert "SET PARSEONLY OFF" in executed_sqls

        res = await exec_ms.execute(
            "SELECT region, gmv FROM orders",
            effective_limit=2,
            check_truncation=True,
        )
        assert res["columns"] == ["region", "gmv"]
        assert res["row_count"] == 2
        assert res["truncated"] is True
        assert any("READ UNCOMMITTED" in s for s in executed_sqls)


@pytest.mark.asyncio
async def test_streaming_preserves_markdown_whitespace():
    assert _extract_chunk_text(" ") == " "
    assert _extract_chunk_text("## ") == "## "
    assert _extract_chunk_text([{"type": "text", "text": "- "}]) == "- "
    assert _extract_chunk_text(None) == ""

    chunks = [
        '{"answer_markdown": "',
        "##",
        " ",
        "核心结论",
        "\\n\\n",
        "-",
        " ",
        "**抖音直播间**",
        "\\n",
        "-",
        " ",
        "**天猫旗舰店**",
        '", "follow_up_suggestions": ["下一步"]}',
    ]

    class _FakeStreamingLlm:
        async def astream(self, _messages):
            for part in chunks:
                yield SimpleNamespace(content=part)

        async def ainvoke(self, _messages):
            raise AssertionError("astream should be used on attempt 0")

    events: list[dict] = []
    fake_runtime = SimpleNamespace(
        stream_writer=events.append,
        context={"llm": _FakeStreamingLlm()},
    )
    state = {
        "query": "为什么3月GMV下滑",
        "sql_results": [],
        "analytics_summary": {},
        "mcp_result": {},
        "assumption_note": "",
    }

    result = await synthesize_node(state, fake_runtime)
    expected = "## 核心结论\n\n- **抖音直播间**\n- **天猫旗舰店**"
    streamed = "".join(e["delta"] for e in events if e.get("type") == "answer_delta")
    final_evt = next(e for e in events if e.get("type") == "answer")

    assert streamed == expected
    assert final_evt["message"] == expected
    assert result["final_answer"] == expected
    assert result["follow_up_suggestions"] == ["下一步"]
