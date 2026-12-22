"""Tests for feedback cancellation/upsert, token cost tracking, quota gate, and Prometheus /metrics."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_metadata_repository,
)
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    KnowledgeBaseModel,
    QueryAuditLogModel,
    QueryFeedbackModel,
    UserModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope
from metric_pilot.observability.metrics import (
    MetricsCallbackHandler,
    TokenUsageTracker,
    current_usage_tracker,
    estimate_llm_cost_cny,
    metrics_registry,
)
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

    def first(self) -> Any:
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

    def add(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        self.store[(type(obj), obj.id)] = obj

    async def refresh(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now

    async def delete(self, obj: Any) -> None:
        self.store.pop((type(obj), obj.id), None)

    async def scalar(self, stmt: Any) -> Any:
        text = str(stmt)
        if "FROM app.query_audit_logs" in text:
            rows = [v for (m, _), v in self.store.items() if m is QueryAuditLogModel]
            return sum(int(getattr(r, "total_tokens", 0) or 0) for r in rows)
        return 0

    async def execute(self, stmt: Any) -> _FakeRes:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}
        if "FROM app.query_feedback" in text:
            rows = [v for (m, _), v in self.store.items() if m is QueryFeedbackModel]
            uid = next((v for k, v in params.items() if k.startswith("user_id")), None)
            mid = next((v for k, v in params.items() if k.startswith("message_id")), None)
            st = next((v for k, v in params.items() if k.startswith("status")), None)
            if uid is not None:
                rows = [r for r in rows if r.user_id == uid]
            if mid is not None:
                rows = [r for r in rows if r.message_id == mid]
            if st is not None:
                rows = [r for r in rows if r.status == st]
            return _FakeRes(rows)
        if "FROM app.query_audit_logs" in text:
            return _FakeRes([v for (m, _), v in self.store.items() if m is QueryAuditLogModel])
        if "FROM app.users" in text:
            return _FakeRes([v for (m, _), v in self.store.items() if m is UserModel])
        return _FakeRes([])


class _InMemoryDb:
    def __init__(self, objects: list[Any]) -> None:
        self.store: dict[tuple[type[Any], str], Any] = {
            (type(obj), obj.id): obj for obj in objects
        }

    @asynccontextmanager
    async def session(self):
        yield _InMemorySession(self.store)


def test_feedback_upsert_and_cancel_permissions(monkeypatch):
    now = datetime.now(timezone.utc)
    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    bob = CurrentUser(id="u_bob", username="bob", display_name="Bob", role="user")
    ref = {"user": alice}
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

        async def get_knowledge_base_scope(self, _kb_id: str) -> KnowledgeBaseScope:
            return scope

    monkeypatch.setattr("metric_pilot.api.routers.feedback.MetadataRepository", _FakeRepo)
    db = _InMemoryDb([kb])
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: ref["user"]

    with TestClient(app) as client:
        r1 = client.post(
            "/api/feedback",
            json={
                "knowledge_base_id": "retail_demo",
                "message_id": "msg_1",
                "rating": "up",
                "query_text": "2025年GMV",
            },
        )
        assert r1.status_code == 201
        fb_id = r1.json()["id"]

        # Submitting again for same (user_id, message_id) updates in place instead of duplicating
        r2 = client.post(
            "/api/feedback",
            json={
                "knowledge_base_id": "retail_demo",
                "message_id": "msg_1",
                "rating": "down",
                "query_text": "2025年GMV",
                "correction_note": "口径需含退款",
            },
        )
        assert r2.status_code == 201
        assert r2.json()["id"] == fb_id
        assert r2.json()["rating"] == "down"

        # Switching down -> up updates in place with same id
        r3 = client.post(
            "/api/feedback",
            json={
                "knowledge_base_id": "retail_demo",
                "message_id": "msg_1",
                "rating": "up",
                "query_text": "2025年GMV",
            },
        )
        assert r3.status_code == 201
        assert r3.json()["id"] == fb_id
        assert r3.json()["rating"] == "up"

        # Bob cannot withdraw Alice's feedback
        ref["user"] = bob
        assert client.delete(f"/api/feedback/{fb_id}").status_code == 403

        # Already-reviewed feedback cannot be modified OR withdrawn by regular user
        ref["user"] = alice
        db.store[(QueryFeedbackModel, fb_id)].status = "approved"
        assert client.delete(f"/api/feedback/{fb_id}").status_code == 400
        locked_edit = client.post(
            "/api/feedback",
            json={
                "knowledge_base_id": "retail_demo",
                "message_id": "msg_1",
                "rating": "down",
                "query_text": "2025年GMV",
            },
        )
        assert locked_edit.status_code == 400

        # Pending feedback can be withdrawn by owner
        db.store[(QueryFeedbackModel, fb_id)].status = "pending"
        assert client.delete(f"/api/feedback/{fb_id}").status_code == 200
        assert (QueryFeedbackModel, fb_id) not in db.store


def test_metrics_callback_and_cost_estimation():
    metrics_registry.reset()
    settings = Settings(
        llm_input_price_per_1m=2.0,
        llm_output_price_per_1m=8.0,
        llm_fast_input_price_per_1m=1.0,
        llm_fast_output_price_per_1m=2.0,
    )
    assert estimate_llm_cost_cny(1_000_000, 500_000, tier="strong", settings=settings) == 6.0
    assert estimate_llm_cost_cny(1_000_000, 500_000, tier="fast", settings=settings) == 2.0

    tracker = TokenUsageTracker()
    tok = current_usage_tracker.set(tracker)
    try:
        cb_fast = MetricsCallbackHandler(tier="fast", settings=settings)
        cb_fast.on_llm_end(
            SimpleNamespace(
                llm_output={"token_usage": {"prompt_tokens": 1000, "completion_tokens": 500}}
            )
        )
        cb_strong = MetricsCallbackHandler(tier="strong", settings=settings)
        cb_strong.on_llm_end(
            SimpleNamespace(
                llm_output={},
                generations=[
                    [
                        SimpleNamespace(
                            message=SimpleNamespace(
                                usage_metadata={"input_tokens": 2000, "output_tokens": 1000}
                            )
                        )
                    ]
                ],
            )
        )
        cb_strong.on_llm_error(TimeoutError("request timeout"))
    finally:
        current_usage_tracker.reset(tok)

    assert tracker.prompt_tokens == 3000
    assert tracker.completion_tokens == 1500
    assert tracker.total_tokens == 4500
    assert tracker.llm_calls == 2
    assert tracker.estimated_cost_cny > 0

    snap = metrics_registry.snapshot()
    assert snap["llm_total_tokens"] == 4500
    assert snap["llm_error_count"] == 1
    assert snap["llm_error_breakdown"].get("timeout") == 1


def test_chat_daily_token_quota_blocks_request():
    metrics_registry.reset()
    now = datetime.now(timezone.utc)
    alice = CurrentUser(id="u_quota", username="alice", display_name="Alice", role="user")
    user_row = UserModel(
        id="u_quota",
        username="alice",
        display_name="Alice",
        password_hash="x",
        role="user",
        is_active=True,
        daily_token_quota=1000,
        created_at=now,
        updated_at=now,
    )
    audit_row = QueryAuditLogModel(
        id="aud_q1",
        user_id="u_quota",
        username="alice",
        knowledge_base_id="retail_demo",
        mode="auto",
        query_text="old",
        sql_count=1,
        sql_preview="",
        status="ok",
        elapsed_ms=1000,
        total_tokens=1200,
        created_at=now,
    )
    db = _InMemoryDb([user_row, audit_row])

    class _NeverCalledRepo:
        async def get_knowledge_base_scope(self, _kb_id: str) -> Any:
            raise AssertionError("Should be blocked by quota before KB lookup")

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_metadata_repository] = lambda: _NeverCalledRepo()
    app.dependency_overrides[get_current_user] = lambda: alice

    with TestClient(app) as client:
        resp = client.post(
            "/api/chat",
            json={"query": "2025年GMV", "knowledge_base_id": "retail_demo"},
        )
        assert resp.status_code == 200
        events = [
            json.loads(line[6:])
            for line in resp.text.splitlines()
            if line.startswith("data: ")
        ]
        assert any(e["type"] == "error" and "配额已用尽" in e["message"] for e in events)
        assert any(e["type"] == "done" for e in events)

    assert metrics_registry.snapshot()["quota_rejections"] == 1


def test_prometheus_metrics_endpoint_and_admin_observability_rbac():
    metrics_registry.reset()
    now = datetime.now(timezone.utc)
    admin = CurrentUser(id="u_admin", username="admin", display_name="Admin", role="admin")
    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    ref = {"user": alice}

    u_obj = UserModel(
        id="u_alice",
        username="alice",
        display_name="Alice",
        password_hash="x",
        role="user",
        is_active=True,
        daily_token_quota=50000,
        created_at=now,
        updated_at=now,
    )
    aud_obj = QueryAuditLogModel(
        id="aud_obs1",
        user_id="u_alice",
        username="alice",
        knowledge_base_id="retail_demo",
        mode="auto",
        query_text="2025年GMV",
        sql_count=1,
        sql_preview="SELECT 1",
        status="ok",
        elapsed_ms=1500,
        prompt_tokens=800,
        completion_tokens=200,
        total_tokens=1000,
        llm_calls=2,
        estimated_cost_cny=0.0032,
        created_at=now,
    )
    db = _InMemoryDb([u_obj, aud_obj])
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: ref["user"]

    with TestClient(app) as client:
        # Unprotected /metrics works by default
        m_res = client.get("/metrics")
        assert m_res.status_code == 200
        assert "metricpilot_http_requests_total" in m_res.text

        # When METRICS_API_KEY is set, require Bearer auth
        app.state.settings = Settings(app_secret_key="m-sec", metrics_api_key="prom-secret")
        assert client.get("/metrics").status_code == 401
        assert (
            client.get("/metrics", headers={"Authorization": "Bearer prom-secret"}).status_code
            == 200
        )

        # /api/admin/observability requires admin role
        assert client.get("/api/admin/observability").status_code == 403
        ref["user"] = admin
        app.dependency_overrides[get_app_settings] = lambda: app.state.settings
        obs = client.get("/api/admin/observability?days=7")
        assert obs.status_code == 200
        body = obs.json()
        assert body["summary"]["today_tokens"] == 1000
        assert body["summary"]["period_queries"] == 1
        assert body["summary"]["metrics_protected"] is True
        assert body["top_users"][0]["username"] == "alice"
        assert body["top_kbs"][0]["knowledge_base_id"] == "retail_demo"
        assert len(body["daily_trend"]) == 7
