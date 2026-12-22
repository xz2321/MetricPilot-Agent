"""Tests for enterprise team sharing, RLS/masking, OIDC SSO, StarRocks/Doris, drift, and HA."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.api.main import create_app
from metric_pilot.api.routers.sso import _create_sso_state, _verify_sso_state
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.drift import compute_schema_drift
from metric_pilot.db.models import (
    DepartmentModel,
    KbAccessPolicyModel,
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope, can_access_kb
from metric_pilot.security.auth import CurrentUser, decode_access_token
from metric_pilot.security.data_policy import (
    MaskRule,
    PolicyEnforcedQueryExecutor,
    RlsRule,
    apply_column_masking,
    apply_rls_to_sql,
    mask_value,
)
from metric_pilot.security.rate_limit import SlidingWindowRateLimiter
from metric_pilot.security.sql_guard import validate_and_rewrite_sql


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
    def __init__(self, store: dict[Any, Any]) -> None:
        self.store = store

    async def __aenter__(self) -> "_InMemorySession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def begin(self):
        return self

    def _key(self, obj: Any) -> Any:
        m = type(obj)
        if m is UserDepartmentModel:
            return (m, (obj.user_id, obj.department_id))
        if m is KnowledgeBaseDepartmentModel:
            return (m, (obj.knowledge_base_id, obj.department_id))
        return (m, obj.id)

    async def get(self, model: type[Any], key: Any) -> Any:
        return self.store.get((model, key))

    def add(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        self.store[self._key(obj)] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now

    async def delete(self, obj: Any) -> None:
        self.store.pop(self._key(obj), None)

    async def execute(self, stmt: Any) -> _FakeRes:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}
        if text.lstrip().upper().startswith("DELETE FROM APP.USER_DEPARTMENTS"):
            uid = next((v for k, v in params.items() if k.startswith("user_id")), None)
            for k in [k for k in self.store if k[0] is UserDepartmentModel and k[1][0] == uid]:
                self.store.pop(k, None)
            return _FakeRes([])
        if "FROM app.departments" in text:
            rows = [v for (m, _), v in self.store.items() if m is DepartmentModel]
            nm = next((v for k, v in params.items() if k.startswith("name")), None)
            if nm is not None:
                rows = [r for r in rows if r.name == nm]
            return _FakeRes(rows)
        if "FROM app.users" in text:
            rows = [v for (m, _), v in self.store.items() if m is UserModel]
            sub = next((v for k, v in params.items() if k.startswith("sso_subject")), None)
            un = next((v for k, v in params.items() if k.startswith("username")), None)
            if sub is not None:
                rows = [r for r in rows if r.sso_subject == sub]
            if un is not None:
                rows = [r for r in rows if r.username == un]
            return _FakeRes(rows)
        if "FROM app.kb_access_policies" in text:
            rows = [v for (m, _), v in self.store.items() if m is KbAccessPolicyModel]
            return _FakeRes(rows)
        return _FakeRes([])


class _InMemoryDb:
    def __init__(self, objects: list[Any]) -> None:
        self.store: dict[Any, Any] = {}
        sess = _InMemorySession(self.store)
        for obj in objects:
            sess.add(obj)

    @asynccontextmanager
    async def session(self):
        yield _InMemorySession(self.store)


def test_team_sharing_can_access_kb():
    scope = KnowledgeBaseScope(
        id="finance_kb",
        name="财务库",
        description="",
        dialect="postgres",
        schema_name="dw",
        allowed_tables={"fact_ledger"},
        owner_id="u_owner",
        visibility="team",
        department_ids=frozenset({"dept_fin"}),
    )
    assert can_access_kb(scope, "u_admin", is_admin=True) is True
    assert can_access_kb(scope, "u_owner", is_admin=False) is True
    assert (
        can_access_kb(scope, "u_alice", is_admin=False, user_department_ids=["dept_fin"]) is True
    )
    assert (
        can_access_kb(scope, "u_bob", is_admin=False, user_department_ids=["dept_sales"]) is False
    )
    assert can_access_kb(scope, "u_bob", is_admin=False, user_department_ids=[]) is False


def test_apply_rls_to_sql_aliases_joins_and_empty_deny():
    sql = (
        "SELECT o.order_id, c.region FROM fact_orders o "
        "JOIN dim_channels c ON o.channel_id = c.channel_id WHERE o.gmv > 0"
    )
    rewritten_pg = apply_rls_to_sql(
        sql,
        dialect="postgres",
        rules=[RlsRule(table_name="dim_channels", column_name="region", allowed_values=("华东", "华南"))],
    )
    assert "c.region IN ('华东', '华南')" in rewritten_pg
    assert "o.gmv > 0" in rewritten_pg

    rewritten_sr = apply_rls_to_sql(
        "SELECT * FROM fact_orders",
        dialect="starrocks",
        rules=[RlsRule(table_name="fact_orders", column_name="region", allowed_values=("华北",))],
    )
    assert "fact_orders.region = '华北'" in rewritten_sr

    denied = apply_rls_to_sql(
        "SELECT * FROM fact_orders",
        dialect="postgres",
        rules=[RlsRule(table_name="fact_orders", column_name="region", allowed_values=())],
    )
    assert "1 = 0" in denied


async def test_column_masking_and_policy_executor():
    assert mask_value("13812345678", "phone") == "138****5678"
    assert mask_value("alice@company.com", "email") == "al***@company.com"
    assert mask_value("310101199001011234", "id_card") == "3101**********1234"
    assert mask_value("secret", "redact") == "***已脱敏***"
    assert str(mask_value("secret", "hash")).startswith("sha256:")

    rows = [{"customer_phone": "13900001111", "region": "华东", "gmv": 100}]
    masked = apply_column_masking(
        ["customer_phone", "region", "gmv"],
        rows,
        [MaskRule(table_name="", column_name="customer_phone", strategy="phone")],
    )
    assert masked[0]["customer_phone"] == "139****1111"
    assert masked[0]["gmv"] == 100

    seen_sql: list[str] = []

    class _InnerExec:
        async def explain(self, sql: str) -> None:
            seen_sql.append(f"EXPLAIN:{sql}")

        async def execute(self, sql: str, *, effective_limit: int, check_truncation: bool):
            seen_sql.append(sql)
            return {
                "columns": ["phone", "gmv"],
                "rows": [{"phone": "13900001111", "gmv": 200}],
                "row_count": 1,
                "truncated": False,
                "row_limit": effective_limit,
            }

    wrapper = PolicyEnforcedQueryExecutor(
        _InnerExec(),
        dialect="postgres",
        rls_rules=[RlsRule(table_name="fact_orders", column_name="region", allowed_values=("华东",))],
        mask_rules=[MaskRule(table_name="", column_name="phone", strategy="phone")],
    )
    out = await wrapper.execute(
        "SELECT phone, gmv FROM fact_orders", effective_limit=10, check_truncation=False
    )
    assert "华东" in seen_sql[-1]
    assert out["rows"][0]["phone"] == "139****1111"


def test_admin_departments_and_policies_crud():
    now = datetime.now(timezone.utc)
    admin = CurrentUser(id="u_admin", username="admin", display_name="Admin", role="admin")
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
    user = UserModel(
        id="u_alice",
        username="alice",
        display_name="Alice",
        password_hash="x",
        role="user",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db = _InMemoryDb([kb, user])
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin

    with TestClient(app) as client:
        d = client.post("/api/admin/departments", json={"name": "华东销售部", "description": "区域组"})
        assert d.status_code == 201
        dept_id = d.json()["id"]

        assigned = client.put(
            "/api/admin/users/u_alice/departments", json={"department_ids": [dept_id]}
        )
        assert assigned.status_code == 200
        assert assigned.json()["department_ids"] == [dept_id]

        # Reject invalid SQL identifier in policy column
        bad_pol = client.post(
            "/api/admin/policies",
            json={
                "knowledge_base_id": "retail_demo",
                "name": "Bad",
                "policy_type": "rls",
                "column_name": "region; DROP TABLE x",
            },
        )
        assert bad_pol.status_code == 400

        pol = client.post(
            "/api/admin/policies",
            json={
                "knowledge_base_id": "retail_demo",
                "name": "华东行过滤",
                "target_type": "department",
                "target_id": dept_id,
                "policy_type": "rls",
                "table_name": "fact_orders",
                "column_name": "region",
                "allowed_values": ["华东"],
            },
        )
        assert pol.status_code == 201
        pol_id = pol.json()["id"]
        assert client.patch(f"/api/admin/policies/{pol_id}", json={"is_enabled": False}).status_code == 200
        assert client.delete(f"/api/admin/policies/{pol_id}").status_code == 200
        assert client.delete(f"/api/admin/departments/{dept_id}").status_code == 200


def test_oidc_sso_flow_and_tampered_state(monkeypatch: pytest.MonkeyPatch):
    now = datetime.now(timezone.utc)
    dept = DepartmentModel(id="dept_fin", name="财务部", description="", created_at=now, updated_at=now)
    db = _InMemoryDb([dept])
    settings = Settings(
        app_secret_key="sso-secret",
        sso_oidc_enabled=True,
        sso_oidc_provider_name="飞书企业登录",
        sso_oidc_client_id="cid_123",
        sso_oidc_client_secret="csec_456",
        sso_oidc_authorize_url="https://idp.example.com/authorize",
        sso_oidc_token_url="https://idp.example.com/token",
        sso_oidc_userinfo_url="https://idp.example.com/userinfo",
        sso_oidc_redirect_uri="http://localhost:8000/api/auth/sso/callback",
        sso_frontend_redirect_url="http://localhost:5173/",
    )

    async def _fake_exchange(_code: str, _settings: Settings, **_kw: Any) -> dict[str, Any]:
        return {
            "sub": "feishu_uid_99",
            "preferred_username": "zhangsan@corp.com",
            "name": "张三",
            "department": "财务部",
        }

    monkeypatch.setattr("metric_pilot.api.routers.sso._exchange_code_and_fetch_userinfo", _fake_exchange)
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.dependency_overrides[get_app_settings] = lambda: settings

    with TestClient(app) as client:
        provs = client.get("/api/auth/sso/providers").json()
        assert len(provs) == 1 and provs[0]["name"] == "飞书企业登录"

        login_resp = client.get("/api/auth/sso/login", follow_redirects=False)
        assert login_resp.status_code == 302
        qs = parse_qs(urlparse(login_resp.headers["location"]).query)
        state = qs["state"][0]
        assert _verify_sso_state(state, settings) is True
        assert _verify_sso_state(state + "tamper", settings) is False

        # Tampered state rejected
        assert (
            client.get("/api/auth/sso/callback?code=abc&state=bad.state", follow_redirects=False).status_code
            == 400
        )

        # Valid callback provisions user, links department, redirects with JWT fragment
        valid_state = _create_sso_state(settings)
        cb = client.get(
            f"/api/auth/sso/callback?code=ok_code&state={valid_state}",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        loc = cb.headers["location"]
        assert loc.startswith("http://localhost:5173/#sso_token=")
        token = loc.split("#sso_token=", 1)[1]
        payload = decode_access_token(token, settings)
        assert payload["username"] == "zhangsan"
        assert (UserDepartmentModel, (payload["sub"], "dept_fin")) in db.store


def test_starrocks_doris_sql_guard_drift_and_redis_fail_open():
    for dialect in ("starrocks", "doris"):
        res = validate_and_rewrite_sql(
            "SELECT region, SUM(gmv) AS gmv FROM fact_orders GROUP BY region",
            dialect=dialect,  # type: ignore[arg-type]
            allowed_tables={"fact_orders"},
            allowed_schema="sales_dw",
            max_rows=500,
        )
        assert res.referenced_tables == ["fact_orders"]

    drift = compute_schema_drift(
        expected_columns={
            "fact_orders": {"order_id": "text", "gmv": "numeric(18,2)", "old_col": "text"},
            "dim_deleted": {"id": "int"},
        },
        live_columns={
            "fact_orders": {"order_id": "character varying", "gmv": "text", "new_col": "bigint"},
        },
    )
    assert drift["has_drift"] is True
    assert drift["missing_tables"] == ["dim_deleted"]
    assert drift["added_columns"] == [{"table": "fact_orders", "column": "new_col", "live_type": "bigint"}]
    assert drift["removed_columns"] == [{"table": "fact_orders", "column": "old_col", "expected_type": "text"}]
    assert len(drift["type_changed_columns"]) == 1

    # Redis unreachable -> gracefully falls back to in-memory sliding window
    limiter = SlidingWindowRateLimiter("redis://127.0.0.1:6399/0")
    limiter.hit("k1", 60)
    limiter.hit("k1", 60)
    assert limiter.check("k1", 2, 60) >= 1
    limiter.reset("k1")
    assert limiter.check("k1", 2, 60) == 0
