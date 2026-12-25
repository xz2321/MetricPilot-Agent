"""Tests for Phase 1–4 optimizations: shared streaming, lineage, KB bundle, startup security, logout/refresh, and upload cleanup."""

import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from metric_pilot.agents.streaming import stream_json_field
from metric_pilot.api.dependencies import get_app_settings, get_db_manager, get_embedding_provider
from metric_pilot.api.main import create_app
from metric_pilot.api.routers.chat import _extract_tables_from_sqls
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    AdminAuditLogModel,
    ColumnMetaModel,
    GoldenSqlExampleModel,
    MetricMetaModel,
    TableMetaModel,
    UserModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope
from metric_pilot.ingestion.job_runner import cleanup_expired_uploads
from metric_pilot.security.auth import (
    CurrentUser,
    create_access_token,
    hash_password,
    token_blacklist,
)
from metric_pilot.security.startup_guard import (
    check_security_posture,
    enforce_production_security,
)


@pytest.mark.asyncio
async def test_stream_json_field_preserves_whitespace_for_report_summary():
    chunks = [
        '{"executive_summary": "',
        "3月",
        " ",
        "GMV 同比",
        " ",
        "下降 31.1%",
        "\\n",
        "-",
        " ",
        "抖音渠道下滑最明显",
        '", "key_findings": []}',
    ]

    class _FakeStreamLlm:
        async def astream(self, _messages):
            for c in chunks:
                yield SimpleNamespace(content=c)

    events: list[dict] = []
    raw = await stream_json_field(
        _FakeStreamLlm(),
        [],
        field_name="executive_summary",
        writer=events.append,
        event_type="report_summary_delta",
        extra_payload={"report_id": "rep_1"},
    )
    streamed = "".join(e["delta"] for e in events if e["type"] == "report_summary_delta")
    assert streamed == "3月 GMV 同比 下降 31.1%\n- 抖音渠道下滑最明显"
    assert all(e["report_id"] == "rep_1" for e in events)
    assert raw.startswith('{"executive_summary":')


def test_extract_tables_from_sqls_excludes_ctes():
    sqls = [
        {
            "sql": (
                "WITH monthly AS (SELECT order_id, gmv FROM dw.fact_orders) "
                "SELECT c.channel_name, SUM(m.gmv) FROM monthly m "
                "JOIN dw.dim_channels c ON c.channel_id = m.order_id GROUP BY c.channel_name"
            )
        },
        {"sql": "SELECT COUNT(*) FROM dw.fact_orders"},
    ]
    tables = _extract_tables_from_sqls(sqls, "postgres")
    assert set(tables) == {"fact_orders", "dim_channels"}
    assert "monthly" not in tables


def test_startup_security_guard_dev_warns_and_prod_blocks():
    weak = Settings(
        app_env="development",
        jwt_secret_key="",
        app_secret_key="",
        default_admin_password="admin123456",
        cors_allowed_origins="",
    )
    issues = check_security_posture(weak)
    assert len(issues) >= 4
    # Dev only warns, does not raise
    assert enforce_production_security(weak) == issues

    weak_prod = Settings(
        app_env="production",
        jwt_secret_key="short",
        app_secret_key="short",
        default_admin_password="admin123456",
        cors_allowed_origins="*",
    )
    with pytest.raises(RuntimeError, match="生产环境安全校验未通过"):
        enforce_production_security(weak_prod)

    strong_prod = Settings(
        app_env="production",
        jwt_secret_key="x" * 32,
        app_secret_key="y" * 24,
        default_admin_password="VeryStrongAdminPassword!2026",
        cors_allowed_origins="https://bi.example.com",
    )
    assert enforce_production_security(strong_prod) == []


def test_jwt_logout_blacklist_and_refresh_rotation():
    token_blacklist.clear()
    settings = Settings(jwt_secret_key="test-jwt-secret-key-at-least-24-chars")
    user = UserModel(
        id="u_1",
        username="alice",
        display_name="Alice",
        password_hash=hash_password("strongpass123"),
        role="user",
        is_active=True,
        token_version=1,
    )

    class _FakeScalars:
        def all(self):
            return []

    class _FakeRes:
        def scalars(self):
            return _FakeScalars()

    class _FakeSession:
        async def get(self, model, pk):
            if model is UserModel and pk == "u_1":
                return user
            return None

        async def execute(self, _stmt):
            return _FakeRes()

        @asynccontextmanager
        async def begin(self):
            yield

    class _FakeDb:
        @asynccontextmanager
        async def session(self):
            yield _FakeSession()

    app = create_app()
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_db_manager] = lambda: _FakeDb()
    client = TestClient(app, raise_server_exceptions=True)

    tok1 = create_access_token(
        user_id="u_1",
        username="alice",
        role="user",
        display_name="Alice",
        settings=settings,
        token_version=1,
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code
        == 200
    )

    # Refresh rotates token and revokes old jti
    ref = client.post("/api/auth/refresh", headers={"Authorization": f"Bearer {tok1}"})
    assert ref.status_code == 200
    tok2 = ref.json()["access_token"]
    assert tok2 != tok1
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code
        == 401
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok2}"}).status_code
        == 200
    )

    # Logout revokes tok2
    lo = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok2}"})
    assert lo.status_code == 200
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok2}"}).status_code
        == 401
    )
    token_blacklist.clear()


def test_cleanup_expired_uploads_spares_recent_and_protected(tmp_path: Path):
    stale = tmp_path / "stale.csv"
    recent = tmp_path / "recent.csv"
    protected = tmp_path / "protected.xlsx"
    for p in (stale, recent, protected):
        p.write_text("col\nval\n", encoding="utf-8")

    old_ts = time.time() - 100 * 3600
    os.utime(stale, (old_ts, old_ts))
    os.utime(protected, (old_ts, old_ts))

    removed = cleanup_expired_uploads(
        tmp_path,
        retention_hours=72,
        protected_paths={str(protected)},
    )
    assert removed == 1
    assert not stale.exists()
    assert recent.exists()
    assert protected.exists()


def test_kb_export_and_import_bundle_roundtrip():
    from metric_pilot.api.dependencies import get_current_user, get_metadata_repository

    tbl = TableMetaModel(
        id="t1",
        knowledge_base_id="kb1",
        name="fact_orders",
        role="fact",
        description="old desc",
        row_count=100,
    )
    col = ColumnMetaModel(
        id="c1",
        table_id="t1",
        knowledge_base_id="kb1",
        name="gmv",
        data_type="numeric",
        role="measure",
        description="old col",
        aliases=[],
    )
    metrics: dict[str, MetricMetaModel] = {}
    goldens: list[GoldenSqlExampleModel] = [
        GoldenSqlExampleModel(
            id="g0",
            knowledge_base_id="kb1",
            question="总订单数",
            sql="SELECT COUNT(*) FROM dw.fact_orders LIMIT 100",
            business_rule="全量订单",
            is_active=True,
        )
    ]

    class _FakeScalars:
        def __init__(self, items):
            self._items = list(items)

        def all(self):
            return list(self._items)

    class _FakeRes:
        def __init__(self, items):
            self._items = list(items)

        def scalars(self):
            return _FakeScalars(self._items)

    class _FakeSession:
        async def execute(self, stmt):
            s = str(stmt)
            if "DELETE" in s.upper():
                return _FakeRes([])
            if "table_meta" in s:
                return _FakeRes([tbl])
            if "column_meta" in s:
                return _FakeRes([col])
            if "metric_meta" in s:
                return _FakeRes(list(metrics.values()))
            if "golden_sql_examples" in s:
                return _FakeRes(goldens)
            return _FakeRes([])

        def add(self, obj):
            if isinstance(obj, MetricMetaModel):
                metrics[obj.id] = obj
            elif isinstance(obj, GoldenSqlExampleModel):
                goldens.append(obj)
            elif isinstance(obj, AdminAuditLogModel):
                return None

        @asynccontextmanager
        async def begin(self):
            yield

    class _FakeDb:
        @asynccontextmanager
        async def session(self):
            yield _FakeSession()

    class _FakeRepo:
        async def get_knowledge_base_scope(self, _kb_id):
            return KnowledgeBaseScope(
                id="kb1",
                name="测试库",
                description="测试知识库",
                datasource_id="local_dw",
                datasource_kind="local_dw",
                dialect="postgres",
                schema_name="dw",
                connection_uri_encrypted=None,
                allowed_tables=("fact_orders",),
                visibility="public",
                owner_id="u_admin",
            )

    class _FakeEmbedder:
        async def embed_texts(self, texts):
            return [[0.0] * 4 for _ in texts]

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: _FakeDb()
    app.dependency_overrides[get_metadata_repository] = lambda: _FakeRepo()
    app.dependency_overrides[get_embedding_provider] = lambda: _FakeEmbedder()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id="u_admin", username="admin", display_name="Admin", role="admin"
    )

    editor_payload = {
        "knowledge_base_name": "测试库",
        "knowledge_base_description": "desc",
        "dialect": "postgres",
        "tables": [{"name": "fact_orders", "columns": [{"name": "gmv"}]}],
        "metrics": [],
        "suggested_joins": [],
    }
    with patch(
        "metric_pilot.api.routers.knowledge_bases.get_knowledge_base_editor_payload",
        new=AsyncMock(return_value=editor_payload),
    ):
        client = TestClient(app, raise_server_exceptions=True)
        exp_resp = client.get("/api/knowledge-bases/kb1/export-bundle")
        assert exp_resp.status_code == 200
        assert exp_resp.json()["golden_sqls"][0]["question"] == "总订单数"

        imp_resp = client.post(
            "/api/knowledge-bases/kb1/import-bundle",
            json={
                "schema_version": 1,
                "tables": [
                    {
                        "name": "fact_orders",
                        "description": "new desc",
                        "columns": [
                            {"name": "gmv", "description": "成交总额", "aliases": ["销售额"]}
                        ],
                    }
                ],
                "metrics": [
                    {
                        "name": "GMV",
                        "description": "总成交额",
                        "formula_sql": "SUM(gmv)",
                        "aliases": ["成交额"],
                    }
                ],
                "golden_sqls": [
                    {"question": "查询GMV", "sql": "SELECT SUM(gmv) FROM fact_orders"},
                    {"question": "恶意SQL", "sql": "DROP TABLE fact_orders"},
                ],
            },
        )
        assert imp_resp.status_code == 200
        data = imp_resp.json()
        assert data["tables_updated"] == 1
        assert data["columns_updated"] == 1
        assert data["metrics_upserted"] == 1
        assert data["golden_sqls_imported"] == 1
        assert data["golden_sqls_skipped"] == 1
        assert tbl.description == "new desc"
        assert col.aliases == ["销售额"]
