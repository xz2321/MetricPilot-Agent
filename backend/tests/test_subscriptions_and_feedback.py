"""Tests for scheduled report subscriptions, webhook delivery, feedback review, and Golden SQL."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_embedding_provider,
)
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    GoldenSqlExampleModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    QueryFeedbackModel,
    ReportDeliveryLogModel,
    ReportSubscriptionModel,
    SavedReportModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope
from metric_pilot.reports.scheduler import (
    build_webhook_request,
    compute_next_run_at,
    execute_subscription_delivery,
    mask_webhook_url,
    validate_webhook_url,
)
from metric_pilot.retrieval.retriever import RetrievalBundle, RetrievedGoldenExample
from metric_pilot.security.auth import CurrentUser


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
        self._pending_delete: list[tuple[type[Any], str]] = []

    async def __aenter__(self) -> "_InMemorySession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def begin(self):
        return self

    async def get(self, model: type[Any], key: str) -> Any:
        return self.store.get((model, key))

    def add(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if getattr(obj, "created_at", None) is None and hasattr(obj, "created_at"):
            obj.created_at = now
        if getattr(obj, "updated_at", None) is None and hasattr(obj, "updated_at"):
            obj.updated_at = now
        self.store[(type(obj), obj.id)] = obj

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if getattr(obj, "created_at", None) is None and hasattr(obj, "created_at"):
            obj.created_at = now
        if getattr(obj, "updated_at", None) is None and hasattr(obj, "updated_at"):
            obj.updated_at = now

    async def delete(self, obj: Any) -> None:
        self.store.pop((type(obj), obj.id), None)

    async def scalar(self, stmt: Any) -> Any:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}
        if "FROM app.query_feedback" in text:
            rows = [v for (m, _), v in self.store.items() if m is QueryFeedbackModel]
            for k, v in params.items():
                if k.startswith("status"):
                    rows = [r for r in rows if r.status == v]
                elif k.startswith("rating"):
                    rows = [r for r in rows if r.rating == v]
                elif k.startswith("user_id"):
                    rows = [r for r in rows if r.user_id == v]
            return len(rows)
        if "FROM app.golden_sql_examples" in text:
            rows = [v for (m, _), v in self.store.items() if m is GoldenSqlExampleModel]
            return sum(1 for r in rows if r.is_active)
        return 0

    async def execute(self, stmt: Any) -> _FakeRes:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}
        if text.lstrip().upper().startswith("DELETE FROM APP.METADATA_VECTORS"):
            eid = next((v for k, v in params.items() if k.startswith("entity_id")), None)
            to_del = [
                key
                for key, obj in self.store.items()
                if key[0] is MetadataVectorModel
                and obj.entity_type == "few_shot"
                and (eid is None or obj.entity_id == eid)
            ]
            for key in to_del:
                self.store.pop(key, None)
            return _FakeRes([])
        if "FROM app.report_subscriptions" in text:
            rows = [v for (m, _), v in self.store.items() if m is ReportSubscriptionModel]
            rid = next((v for k, v in params.items() if k.startswith("saved_report_id")), None)
            if rid:
                rows = [r for r in rows if r.saved_report_id == rid]
            return _FakeRes(rows)
        if "FROM app.report_delivery_logs" in text:
            rows = [v for (m, _), v in self.store.items() if m is ReportDeliveryLogModel]
            sid = next((v for k, v in params.items() if k.startswith("subscription_id")), None)
            if sid:
                rows = [r for r in rows if r.subscription_id == sid]
            return _FakeRes(rows)
        if "FROM app.knowledge_bases" in text:
            return _FakeRes([v for (m, _), v in self.store.items() if m is KnowledgeBaseModel])
        if "FROM app.query_feedback" in text:
            rows = [v for (m, _), v in self.store.items() if m is QueryFeedbackModel]
            for k, v in params.items():
                if k.startswith("status"):
                    rows = [r for r in rows if r.status == v]
                elif k.startswith("rating"):
                    rows = [r for r in rows if r.rating == v]
                elif k.startswith("knowledge_base_id"):
                    rows = [r for r in rows if r.knowledge_base_id == v]
                elif k.startswith("user_id"):
                    rows = [r for r in rows if r.user_id == v]
            return _FakeRes(rows)
        if "FROM app.golden_sql_examples" in text:
            rows = [v for (m, _), v in self.store.items() if m is GoldenSqlExampleModel]
            kid = next((v for k, v in params.items() if k.startswith("knowledge_base_id")), None)
            if kid and not isinstance(kid, (list, tuple)):
                rows = [r for r in rows if r.knowledge_base_id == kid]
            return _FakeRes(rows)
        return _FakeRes([])


class _InMemoryDb:
    def __init__(self, objects: list[Any]) -> None:
        self.store: dict[tuple[type[Any], str], Any] = {
            (type(obj), obj.id): obj for obj in objects
        }

    @asynccontextmanager
    async def session(self):
        yield _InMemorySession(self.store)


class _StubEmbedding:
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.1] * 8 for _ in texts]


def test_compute_next_run_at_variants():
    base = datetime(2026, 12, 22, 0, 30, tzinfo=timezone.utc)  # 08:30 CST (Mon/Tue)
    daily_same = compute_next_run_at("daily", "09:00", tz_name="Asia/Shanghai", now=base)
    assert daily_same == datetime(2026, 12, 22, 1, 0, tzinfo=timezone.utc)

    daily_next = compute_next_run_at("daily", "08:00", tz_name="Asia/Shanghai", now=base)
    assert daily_next == datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)

    interval = compute_next_run_at("interval", interval_minutes=3, now=base)
    # Clamped to minimum 5 minutes
    assert (interval - base).total_seconds() == 300

    # Weekly targeting same weekday later in day vs earlier in day
    wd_today = base.weekday()
    weekly_later = compute_next_run_at(
        "weekly", "10:00", schedule_weekday=wd_today, tz_name="Asia/Shanghai", now=base
    )
    assert weekly_later == datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)
    weekly_next = compute_next_run_at(
        "weekly", "07:00", schedule_weekday=wd_today, tz_name="Asia/Shanghai", now=base
    )
    assert (weekly_next - base).days >= 6


def test_validate_webhook_url_ssrf_and_mask():
    for bad in (
        "http://example.com/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/webhook",
        "https://metadata.google.internal/hook",
        "https://user:pass@1.1.1.1/hook",
        "ftp://1.1.1.1/hook",
    ):
        with pytest.raises(ValueError):
            validate_webhook_url(bad)

    assert validate_webhook_url("https://1.1.1.1/bot/v2/hook/abc") == "https://1.1.1.1/bot/v2/hook/abc"
    assert validate_webhook_url("http://127.0.0.1:9000/hook") == "http://127.0.0.1:9000/hook"
    masked = mask_webhook_url("https://open.feishu.cn/open-apis/bot/v2/hook/supersecrettoken1234")
    assert "supersecrettoken" not in masked
    assert masked.endswith("1234")


def test_build_webhook_request_channels_and_signatures():
    url_f, payload_f, _ = build_webhook_request(
        "feishu", "https://1.1.1.1/feishu", "日报", "GMV: 100", secret="sec-1"
    )
    assert url_f == "https://1.1.1.1/feishu"
    assert payload_f["msg_type"] == "interactive"
    assert "sign" in payload_f and "timestamp" in payload_f

    url_d, payload_d, _ = build_webhook_request(
        "dingtalk", "https://1.1.1.1/ding", "日报", "GMV: 100", secret="sec-2"
    )
    qs = parse_qs(urlparse(url_d).query)
    assert "timestamp" in qs and "sign" in qs
    assert payload_d["msgtype"] == "markdown"

    _, payload_w, _ = build_webhook_request("wecom", "https://1.1.1.1/wecom", "日报", "GMV: 100")
    assert payload_w["msgtype"] == "markdown"
    assert "日报" in payload_w["markdown"]["content"]

    _, payload_g, headers_g = build_webhook_request(
        "webhook", "https://1.1.1.1/generic", "日报", "GMV: 100", secret="sec-3"
    )
    assert payload_g["event"] == "metricpilot.report_digest"
    assert "X-MetricPilot-Signature" in headers_g


async def test_subscription_crud_delivery_and_anomaly_skip(monkeypatch: pytest.MonkeyPatch):
    now = datetime.now(timezone.utc)
    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    bob = CurrentUser(id="u_bob", username="bob", display_name="Bob", role="user")
    user_ref = {"user": alice}

    report = SavedReportModel(
        id="rep_1",
        knowledge_base_id="retail_demo",
        owner_id="u_alice",
        title="经营日报",
        subtitle="",
        scope_note="",
        report_json={
            "kb_name": "零售演示库",
            "sections": [
                {
                    "id": "s1",
                    "title": "核心 KPI",
                    "kind": "kpi",
                    "sql": "SELECT SUM(gmv) AS gmv FROM fact_orders",
                    "kpis": [{"key": "gmv", "label": "GMV", "value": "100"}],
                }
            ],
        },
        last_refreshed_at=now,
        created_at=now,
        updated_at=now,
    )
    db = _InMemoryDb([report])
    settings = Settings(app_secret_key=Fernet.generate_key().decode())

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_current_user] = lambda: user_ref["user"]

    with TestClient(app) as client:
        # SSRF blocked
        bad = client.post(
            "/api/reports/rep_1/subscriptions",
            json={
                "name": "Bad",
                "channel_type": "webhook",
                "webhook_url": "https://169.254.169.254/hook",
            },
        )
        assert bad.status_code == 400

        # Create valid subscription (secret URL must never leak)
        created = client.post(
            "/api/reports/rep_1/subscriptions",
            json={
                "name": "每日早报",
                "channel_type": "feishu",
                "webhook_url": "https://1.1.1.1/open-apis/bot/v2/hook/topsecret9999",
                "secret": "my-sign-secret",
                "schedule_kind": "daily",
                "schedule_time": "09:00",
                "only_on_anomaly": True,
            },
        )
        assert created.status_code == 201
        sub_body = created.json()
        assert "topsecret" not in json.dumps(sub_body)
        assert "my-sign-secret" not in json.dumps(sub_body)
        assert sub_body["has_secret"] is True
        sub_id = sub_body["id"]

        # Bob cannot view or delete Alice's subscription
        user_ref["user"] = bob
        assert client.delete(f"/api/report-subscriptions/{sub_id}").status_code == 403
        user_ref["user"] = alice

    # Test execute_subscription_delivery with anomaly skip vs normal send
    scope = KnowledgeBaseScope(
        id="retail_demo",
        name="零售演示库",
        description="",
        dialect="postgres",
        schema_name="dw",
        allowed_tables={"fact_orders"},
        owner_id="u_alice",
        visibility="public",
    )

    class _FakeRepo:
        def __init__(self, _s: Any) -> None:
            pass

        async def get_knowledge_base_scope(self, _kb_id: str) -> KnowledgeBaseScope:
            return scope

    async def _fake_refresh(_db: Any, _st: Any, _sc: Any, sections: list[dict[str, Any]]):
        return [
            {
                **sections[0],
                "status": "done",
                "kpis": [{"key": "gmv", "label": "GMV", "value": "120"}],
            }
        ]

    monkeypatch.setattr("metric_pilot.reports.scheduler.MetadataRepository", _FakeRepo)
    monkeypatch.setattr(
        "metric_pilot.reports.scheduler.refresh_saved_report_sections", _fake_refresh
    )
    monkeypatch.setattr(
        "metric_pilot.reports.scheduler.scan_deterministic_anomalies", lambda _s: []
    )
    sent_payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0, "msg": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        skipped = await execute_subscription_delivery(
            db, settings, sub_id, trigger="manual", http_client=http_client
        )
        assert skipped["status"] == "skipped"
        assert len(sent_payloads) == 0

        # Now emit an anomaly so delivery fires
        monkeypatch.setattr(
            "metric_pilot.reports.scheduler.scan_deterministic_anomalies",
            lambda _s: ["3月退款率飙升至 12%"],
        )
        sent = await execute_subscription_delivery(
            db, settings, sub_id, trigger="scheduled", http_client=http_client
        )
        assert sent["status"] == "ok"
        assert len(sent_payloads) == 1
        assert "3月退款率" in json.dumps(sent_payloads[0], ensure_ascii=False)

    # Delivery logs captured both runs
    app2 = create_app()
    app2.dependency_overrides[get_db_manager] = lambda: db
    app2.dependency_overrides[get_app_settings] = lambda: settings
    app2.dependency_overrides[get_current_user] = lambda: user_ref["user"]
    with TestClient(app2) as client:
        logs = client.get(f"/api/report-subscriptions/{sub_id}/logs").json()
        assert len(logs) == 2


def test_feedback_review_golden_sql_and_prompt_injection(monkeypatch: pytest.MonkeyPatch):
    now = datetime.now(timezone.utc)
    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    admin = CurrentUser(id="u_admin", username="admin", display_name="Admin", role="admin")
    user_ref = {"user": alice}

    kb = KnowledgeBaseModel(
        id="retail_demo",
        name="零售演示库",
        description="",
        datasource_id="local_retail_dw",
        owner_id="u_admin",
        visibility="public",
        created_at=now,
        updated_at=now,
    )
    scope = KnowledgeBaseScope(
        id="retail_demo",
        name="零售演示库",
        description="",
        dialect="postgres",
        schema_name="dw",
        allowed_tables={"fact_orders"},
        owner_id="u_admin",
        visibility="public",
    )

    class _FakeRepo:
        def __init__(self, _s: Any) -> None:
            pass

        async def get_knowledge_base_scope(self, kb_id: str) -> KnowledgeBaseScope | None:
            return scope if kb_id == "retail_demo" else None

    monkeypatch.setattr("metric_pilot.api.routers.feedback.MetadataRepository", _FakeRepo)

    db = _InMemoryDb([kb])
    settings = Settings(app_secret_key="fb-secret", sql_max_rows=500)
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_embedding_provider] = lambda: _StubEmbedding()
    app.dependency_overrides[get_current_user] = lambda: user_ref["user"]

    with TestClient(app) as client:
        sub = client.post(
            "/api/feedback",
            json={
                "knowledge_base_id": "retail_demo",
                "rating": "down",
                "query_text": "2025年净销售额是多少",
                "generated_sql": "SELECT SUM(gmv) FROM fact_orders",
                "correction_note": "净销售额应使用 net_sales 字段",
                "expected_sql": "SELECT SUM(net_sales) AS net_sales FROM fact_orders",
            },
        )
        assert sub.status_code == 201
        fb_id = sub.json()["id"]

        # Standard user cannot review feedback owned by admin KB
        assert (
            client.post(f"/api/feedback/{fb_id}/review", json={"action": "reject"}).status_code
            == 403
        )

        # Admin rejects unsafe SQL promotion
        user_ref["user"] = admin
        unsafe = client.post(
            f"/api/feedback/{fb_id}/review",
            json={"action": "approve", "sql": "DELETE FROM fact_orders"},
        )
        assert unsafe.status_code == 400

        # Admin approves valid SQL -> creates GoldenSqlExampleModel + MetadataVectorModel(few_shot)
        approved = client.post(
            f"/api/feedback/{fb_id}/review",
            json={
                "action": "approve",
                "business_rule": "净销售额统一用 SUM(net_sales)",
            },
        )
        assert approved.status_code == 200
        golden = approved.json()["golden_example"]
        assert golden["is_active"] is True
        assert "net_sales" in golden["sql"]

        vec_rows = [
            v
            for (m, _), v in db.store.items()
            if m is MetadataVectorModel and v.entity_type == "few_shot"
        ]
        assert len(vec_rows) == 1
        assert vec_rows[0].entity_id == golden["id"]

        # Deleting golden removes vector row
        assert client.delete(f"/api/feedback/golden/{golden['id']}").status_code == 200
        assert not [
            v
            for (m, _), v in db.store.items()
            if m is MetadataVectorModel and v.entity_type == "few_shot"
        ]

    # RetrievalBundle renders golden SQL examples into prompt context
    bundle = RetrievalBundle(
        tables=[],
        metrics=[],
        join_edges=[],
        matched_values=[],
        golden_examples=[
            RetrievedGoldenExample(
                id="gold_1",
                question="2025年净销售额是多少",
                sql="SELECT SUM(net_sales) FROM fact_orders",
                business_rule="净销售额统一用 SUM(net_sales)",
            )
        ],
    )
    ctx = bundle.to_prompt_context()
    assert "已验证的黄金 SQL 参考案例" in ctx
    assert "SELECT SUM(net_sales) FROM fact_orders" in ctx
