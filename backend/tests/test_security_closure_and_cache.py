"""Tests for scheduled RLS/masking closure, webhook retries, admin audit, policy preview, and query cache."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from metric_pilot.api.dependencies import get_app_settings, get_current_user, get_db_manager
from metric_pilot.api.main import create_app
from metric_pilot.cache.query_cache import QueryResultCache, compute_policy_fingerprint
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    AdminAuditLogModel,
    KbAccessPolicyModel,
    MessageModel,
    QueryAuditLogModel,
    ReportDeliveryLogModel,
    ReportSubscriptionModel,
    SavedReportModel,
    UserModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope
from metric_pilot.reports.scheduler import _post_webhook, execute_subscription_delivery
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box
from metric_pilot.security.data_policy import MaskRule, RlsRule


class _FakeScalars:
    def __init__(self, items):
        self._items = list(items)

    def all(self):
        return list(self._items)


class _FakeResult:
    def __init__(self, items=None, scalar_val=None):
        self._items = list(items or [])
        self._scalar_val = scalar_val

    def scalars(self):
        return _FakeScalars(self._items)

    def scalar_one_or_none(self):
        return self._items[0] if self._items else None

    def scalar(self):
        return self._scalar_val


class _FakeSession:
    def __init__(self, objects: dict, query_handler=None):
        self._objects = objects
        self._query_handler = query_handler
        self.added = []
        self.committed = False

    async def get(self, model, pk):
        return self._objects.get((model, pk))

    async def execute(self, stmt):
        if self._query_handler:
            return self._query_handler(stmt)
        return _FakeResult([])

    async def scalar(self, stmt):
        if self._query_handler:
            return self._query_handler(stmt).scalar()
        return len([o for o in self.added if isinstance(o, AdminAuditLogModel)])

    def add(self, obj):
        self.added.append(obj)
        pk = getattr(obj, "id", None)
        if pk is not None:
            self._objects[(type(obj), pk)] = obj

    async def commit(self):
        self.committed = True

    async def refresh(self, obj):
        return obj

    @asynccontextmanager
    async def begin(self):
        yield self


class _FakeDbManager:
    def __init__(self, objects: dict, query_handler=None):
        self.objects = objects
        self.query_handler = query_handler
        self.sessions: list[_FakeSession] = []

    @asynccontextmanager
    async def session(self):
        s = _FakeSession(self.objects, self.query_handler)
        self.sessions.append(s)
        yield s


@pytest.mark.asyncio
async def test_webhook_retries_transient_502_then_succeeds():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"code": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        used = await _post_webhook(
            "feishu",
            "https://open.feishu.cn/open-apis/bot/v2/hook/abc",
            {"msg_type": "text"},
            {"Content-Type": "application/json"},
            http_client=client,
            max_retries=3,
            retry_base_seconds=0.0,
        )
    assert used == 2
    assert attempts["count"] == 2


@pytest.mark.asyncio
async def test_webhook_does_not_retry_client_400():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(400, text="invalid payload")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(RuntimeError, match="HTTP 400"):
            await _post_webhook(
                "webhook",
                "https://example.com/hook",
                {"hello": "world"},
                {"Content-Type": "application/json"},
                http_client=client,
                max_retries=3,
                retry_base_seconds=0.0,
            )
    assert attempts["count"] == 1


@pytest.mark.asyncio
async def test_scheduled_delivery_enforces_owner_rls_and_blocks_disabled_user():
    settings = Settings(app_secret_key="test-secret-key-for-fernet-box-0001")
    box = build_secret_box(settings.app_secret_key)
    sub = ReportSubscriptionModel(
        id="sub_rls_1",
        saved_report_id="rep_1",
        owner_id="user_sales",
        name="每日华东播报",
        channel_type="webhook",
        webhook_url_encrypted=box.encrypt("https://example.com/hook"),
        webhook_preview="https://example.com/...",
        schedule_kind="daily",
        schedule_time="09:00",
        interval_minutes=1440,
        only_on_anomaly=False,
        is_enabled=True,
    )
    report = SavedReportModel(
        id="rep_1",
        knowledge_base_id="kb_1",
        owner_id="user_sales",
        title="销售日报",
        subtitle="",
        scope_note="",
        report_json={"sections": [{"id": "s1", "title": "总览", "kind": "kpi", "sql": "SELECT 1"}]},
        last_refreshed_at=datetime.now(timezone.utc),
    )
    user = UserModel(
        id="user_sales",
        username="sales_east",
        display_name="华东销售",
        password_hash="x",
        role="user",
        is_active=True,
    )
    policy = KbAccessPolicyModel(
        id="pol_east",
        knowledge_base_id="kb_1",
        name="华东行权限",
        target_type="user",
        target_id="user_sales",
        policy_type="rls",
        table_name="fact_orders",
        column_name="region",
        allowed_values_json=["华东"],
        mask_strategy="redact",
        is_enabled=True,
    )
    scope = KnowledgeBaseScope(
        id="kb_1",
        name="零售库",
        description="",
        datasource_id="local_retail_dw",
        datasource_kind="local_dw",
        dialect="postgres",
        schema_name="dw",
        allowed_tables={"fact_orders"},
        owner_id="admin_1",
        visibility="public",
    )

    def qhandler(stmt):
        text_sql = str(stmt)
        if "kb_access_policies" in text_sql:
            return _FakeResult([policy])
        return _FakeResult([])

    objects = {
        (ReportSubscriptionModel, "sub_rls_1"): sub,
        (SavedReportModel, "rep_1"): report,
        (UserModel, "user_sales"): user,
    }
    db_mgr = _FakeDbManager(objects, query_handler=qhandler)
    captured = {}

    async def fake_refresh(_db, _st, _scope, sections, *, rls_rules=None, mask_rules=None):
        captured["rls_rules"] = rls_rules
        captured["mask_rules"] = mask_rules
        return sections

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    with (
        patch("metric_pilot.reports.scheduler.MetadataRepository") as mock_repo_cls,
        patch("metric_pilot.reports.scheduler.refresh_saved_report_sections", side_effect=fake_refresh),
        patch("metric_pilot.reports.scheduler.validate_webhook_url"),
    ):
        mock_repo_cls.return_value.get_knowledge_base_scope = AsyncMock(return_value=scope)
        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
            res = await execute_subscription_delivery(
                db_mgr, settings, "sub_rls_1", trigger="manual", http_client=client
            )

    assert res["status"] == "ok"
    assert len(captured["rls_rules"]) == 1
    assert captured["rls_rules"][0].allowed_values == ("华东",)

    # Disabled owner must block delivery
    user.is_active = False
    with (
        patch("metric_pilot.reports.scheduler.MetadataRepository") as mock_repo_cls,
        patch("metric_pilot.reports.scheduler.refresh_saved_report_sections", side_effect=fake_refresh),
    ):
        mock_repo_cls.return_value.get_knowledge_base_scope = AsyncMock(return_value=scope)
        blocked = await execute_subscription_delivery(db_mgr, settings, "sub_rls_1", trigger="manual")
    assert blocked["status"] == "error"
    assert "禁用" in (blocked["error_message"] or "")
    logs = [o for s in db_mgr.sessions for o in s.added if isinstance(o, ReportDeliveryLogModel)]
    assert len(logs) >= 2


def test_admin_audit_logs_and_policy_preview_endpoints():
    admin_user = CurrentUser(id="adm_1", username="admin", display_name="管理员", role="admin")
    target_user = UserModel(
        id="u_1",
        username="alice",
        display_name="Alice",
        password_hash="x",
        role="user",
        is_active=True,
    )
    pol_rls = KbAccessPolicyModel(
        id="p1",
        knowledge_base_id="kb_1",
        name="仅华东",
        target_type="user",
        target_id="u_1",
        policy_type="rls",
        table_name="fact_orders",
        column_name="region",
        allowed_values_json=["华东"],
        mask_strategy="redact",
        is_enabled=True,
    )
    pol_mask = KbAccessPolicyModel(
        id="p2",
        knowledge_base_id="kb_1",
        name="手机号脱敏",
        target_type="all_users",
        target_id="",
        policy_type="mask",
        table_name="fact_orders",
        column_name="phone",
        allowed_values_json=[],
        mask_strategy="phone",
        is_enabled=True,
    )
    audit_row = AdminAuditLogModel(
        id="aaud_1",
        actor_id="adm_1",
        actor_username="admin",
        action="policy.create",
        target_type="policy",
        target_id="p1",
        detail_json={"column_name": "region"},
        created_at=datetime.now(timezone.utc),
    )
    scope = KnowledgeBaseScope(
        id="kb_1",
        name="零售库",
        description="",
        datasource_id="local_retail_dw",
        datasource_kind="local_dw",
        dialect="postgres",
        schema_name="dw",
        allowed_tables={"fact_orders"},
        owner_id="adm_1",
        visibility="public",
    )

    def qhandler(stmt):
        s = str(stmt)
        if "admin_audit_logs" in s:
            return _FakeResult([audit_row], scalar_val=1)
        if "kb_access_policies" in s:
            return _FakeResult([pol_rls, pol_mask])
        return _FakeResult([])

    db_mgr = _FakeDbManager({(UserModel, "u_1"): target_user}, query_handler=qhandler)
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_db_manager] = lambda: db_mgr
    app.dependency_overrides[get_app_settings] = lambda: Settings(
        app_secret_key="test", run_embedded_workers=False
    )

    fake_exec = SimpleNamespace(
        execute=AsyncMock(
            return_value={
                "columns": ["region", "phone"],
                "rows": [{"region": "华东", "phone": "13812345678"}],
                "row_count": 1,
                "truncated": False,
            }
        )
    )
    with (
        TestClient(app) as client,
        patch("metric_pilot.api.routers.admin_access.MetadataRepository") as mock_repo_cls,
        patch("metric_pilot.api.routers.admin_access.resolve_query_executor", return_value=fake_exec),
    ):
        mock_repo_cls.return_value.get_knowledge_base_scope = AsyncMock(return_value=scope)

        r_logs = client.get("/api/admin/admin-audit-logs")
        assert r_logs.status_code == 200
        assert r_logs.json()["total"] == 1
        assert r_logs.json()["items"][0]["action"] == "policy.create"

        r_prev = client.post(
            "/api/admin/policies/preview",
            json={
                "user_id": "u_1",
                "knowledge_base_id": "kb_1",
                "sql": "SELECT region, phone FROM fact_orders LIMIT 5",
                "execute_sample": True,
            },
        )
        assert r_prev.status_code == 200
        body = r_prev.json()
        assert body["can_access_kb"] is True
        assert "region" in body["rewritten_sql"]
        assert "华东" in body["rewritten_sql"]
        assert body["sample_rows"][0]["phone"] == "138****5678"


@pytest.mark.asyncio
async def test_record_admin_audit_gracefully_adds_row():
    sess = _FakeSession({})
    actor = CurrentUser(id="adm_1", username="admin", display_name="Admin", role="admin")
    await record_admin_audit(
        sess,
        actor=actor,
        action="kb.delete",
        target_type="knowledge_base",
        target_id="kb_x",
        detail={"reason": "cleanup"},
    )
    assert len(sess.added) == 1
    assert isinstance(sess.added[0], AdminAuditLogModel)
    assert sess.added[0].action == "kb.delete"


def test_query_result_cache_policy_isolation_and_invalidation():
    cache = QueryResultCache(ttl_seconds=60, max_entries=16)
    fp_east = compute_policy_fingerprint(
        [RlsRule("fact_orders", "region", ("华东",))],
        [MaskRule("fact_orders", "phone", "phone")],
    )
    fp_west = compute_policy_fingerprint(
        [RlsRule("fact_orders", "region", ("华西",))],
        [MaskRule("fact_orders", "phone", "phone")],
    )
    assert fp_east != fp_west

    cache.set("kb_1", "auto", "  今年 销售额  ", fp_east, {"answer": "华东 100"})
    assert cache.get("kb_1", "auto", "今年 销售额", fp_east) == {"answer": "华东 100"}
    assert cache.get("kb_1", "auto", "今年 销售额", fp_west) is None

    cache.invalidate_kb("kb_1")
    assert cache.get("kb_1", "auto", "今年 销售额", fp_east) is None


def test_audit_log_detail_returns_full_sql_and_fallback():
    admin_user = CurrentUser(id="adm_1", username="admin", display_name="管理员", role="admin")
    now = datetime.now(timezone.utc)
    log_with_session = QueryAuditLogModel(
        id="aud_full_1",
        user_id="adm_1",
        username="admin",
        knowledge_base_id="retail_demo",
        session_id="sess_1",
        mode="auto",
        query_text="按月看成交总额",
        sql_count=2,
        sql_preview="SELECT 1...",
        status="ok",
        elapsed_ms=3200,
        prompt_tokens=1000,
        completion_tokens=200,
        total_tokens=1200,
        llm_calls=2,
        estimated_cost_cny=0.0036,
        created_at=now,
    )
    log_no_session = QueryAuditLogModel(
        id="aud_fallback_1",
        user_id="adm_1",
        username="admin",
        knowledge_base_id="retail_demo",
        session_id=None,
        mode="auto",
        query_text="旧记录",
        sql_count=1,
        sql_preview="SELECT SUM(gmv) FROM fact_orders",
        status="ok",
        elapsed_ms=1500,
        created_at=now,
    )
    user_msg = MessageModel(
        id="m_u",
        session_id="sess_1",
        role="user",
        content="按月看成交总额",
        payload_json={},
        created_at=now,
    )
    asst_msg = MessageModel(
        id="m_a",
        session_id="sess_1",
        role="assistant",
        content="2025 年各月 GMV 稳步上升",
        payload_json={
            "sqls": ["SELECT month, SUM(gmv) FROM fact_orders GROUP BY month"],
            "report": {
                "sections": [
                    {"title": "趋势卡片", "sql": "SELECT order_date, gmv FROM fact_orders"}
                ]
            },
            "cache_hit": True,
        },
        created_at=now,
    )

    def qhandler(stmt):
        if "messages" in str(stmt):
            return _FakeResult([user_msg, asst_msg])
        return _FakeResult([])

    db_mgr = _FakeDbManager(
        {
            (QueryAuditLogModel, "aud_full_1"): log_with_session,
            (QueryAuditLogModel, "aud_fallback_1"): log_no_session,
        },
        query_handler=qhandler,
    )
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_db_manager] = lambda: db_mgr
    app.dependency_overrides[get_app_settings] = lambda: Settings(
        app_secret_key="test", run_embedded_workers=False
    )

    with TestClient(app) as client:
        r1 = client.get("/api/admin/audit-logs/aud_full_1")
        assert r1.status_code == 200
        d1 = r1.json()
        assert len(d1["sql_entries"]) == 2
        assert "GROUP BY month" in d1["sql_entries"][0]["sql"]
        assert d1["sql_entries"][1]["title"] == "趋势卡片"
        assert d1["answer_text"] == "2025 年各月 GMV 稳步上升"
        assert d1["cache_hit"] is True
        assert d1["session_deleted"] is False

        r2 = client.get("/api/admin/audit-logs/aud_fallback_1")
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["session_deleted"] is True
        assert d2["sql_entries"] == [{"title": "SQL 摘要", "sql": "SELECT SUM(gmv) FROM fact_orders"}]


def test_audit_log_batch_delete_and_clear_endpoints():
    admin_user = CurrentUser(id="adm_1", username="admin", display_name="管理员", role="admin")
    executed_sqls: list[str] = []

    def qhandler(stmt):
        executed_sqls.append(str(stmt))
        res = _FakeResult([])
        res.rowcount = 2
        return res

    db_mgr = _FakeDbManager({}, query_handler=qhandler)
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_db_manager] = lambda: db_mgr
    app.dependency_overrides[get_app_settings] = lambda: Settings(
        app_secret_key="test", run_embedded_workers=False
    )

    with TestClient(app) as client:
        r_batch_sql = client.post(
            "/api/admin/audit-logs/batch-delete",
            json={"ids": ["aud_1", "aud_2"]},
        )
        assert r_batch_sql.status_code == 200
        assert r_batch_sql.json() == {"status": "ok", "deleted_count": 2}

        r_clear_sql = client.delete("/api/admin/audit-logs")
        assert r_clear_sql.status_code == 200
        assert r_clear_sql.json() == {"status": "ok", "deleted_count": 2}

        r_batch_adm = client.post(
            "/api/admin/admin-audit-logs/batch-delete",
            json={"ids": ["aaud_1", "aaud_2"]},
        )
        assert r_batch_adm.status_code == 200
        assert r_batch_adm.json() == {"status": "ok", "deleted_count": 2}

        r_clear_adm = client.delete("/api/admin/admin-audit-logs")
        assert r_clear_adm.status_code == 200
        assert r_clear_adm.json() == {"status": "ok", "deleted_count": 2}

    assert any("DELETE FROM app.query_audit_logs" in s or "DELETE FROM query_audit_logs" in s for s in executed_sqls)
    assert any("DELETE FROM app.admin_audit_logs" in s or "DELETE FROM admin_audit_logs" in s for s in executed_sqls)
