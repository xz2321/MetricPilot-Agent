"""Tests for Saved Reports CRUD and Zero-LLM parallel SQL refresh."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi.testclient import TestClient
from test_api_smoke import TEST_ADMIN

from metric_pilot.api.dependencies import get_current_user, get_db_manager, get_llm
from metric_pilot.api.main import create_app
from metric_pilot.api.routers import reports as reports_router_mod
from metric_pilot.db.models import KnowledgeBaseModel, SavedReportModel
from metric_pilot.db.repositories import KnowledgeBaseScope, MetadataRepository


class _BoomLLM:
    """Guardrail fake LLM that fails loudly if zero-LLM refresh tries to call an LLM."""

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Zero-LLM refresh must not invoke any LLM")

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Zero-LLM refresh must not invoke any LLM")


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> "_FakeResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeSession:
    def __init__(self, store: "_FakeSavedReportStore") -> None:
        self._store = store

    @asynccontextmanager
    async def begin(self):
        yield

    async def get(self, model: Any, pk: str) -> Any:
        if model is KnowledgeBaseModel:
            return self._store.kbs.get(pk)
        if model is SavedReportModel:
            return self._store.reports.get(pk)
        return None

    def add(self, obj: Any) -> None:
        if isinstance(obj, SavedReportModel):
            now = datetime.now(timezone.utc)
            if not getattr(obj, "created_at", None):
                obj.created_at = now
            obj.updated_at = now
            self._store.reports[obj.id] = obj

    async def delete(self, obj: Any) -> None:
        if isinstance(obj, SavedReportModel):
            self._store.reports.pop(obj.id, None)

    async def refresh(self, obj: Any) -> None:
        if isinstance(obj, SavedReportModel):
            now = datetime.now(timezone.utc)
            if not getattr(obj, "created_at", None):
                obj.created_at = now
            obj.updated_at = now

    async def execute(self, stmt: Any) -> _FakeResult:
        rows = sorted(
            self._store.reports.values(),
            key=lambda r: r.updated_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        return _FakeResult(rows)


class _FakeSavedReportStore:
    def __init__(self) -> None:
        self.kbs: dict[str, Any] = {
            "retail_demo": KnowledgeBaseModel(
                id="retail_demo",
                name="全渠道零售经营数据",
                description="演示数据集",
            )
        }
        self.reports: dict[str, SavedReportModel] = {}


class _FakeDbManager:
    def __init__(self) -> None:
        self.store = _FakeSavedReportStore()

    async def ping(self) -> bool:
        return True

    @asynccontextmanager
    async def session(self):
        yield _FakeSession(self.store)


class _FakeQueryExecutor:
    def __init__(self) -> None:
        self.executed_sqls: list[str] = []

    async def execute(
        self,
        sql: str,
        effective_limit: int = 1000,
        check_truncation: bool = True,
    ) -> dict[str, Any]:
        self.executed_sqls.append(sql)
        lowered = sql.lower()
        if "month" in lowered:
            rows = [
                {"month": "2026-10", "gmv": 120000.0},
                {"month": "2026-11", "gmv": 185000.0},
            ]
            cols = ["month", "gmv"]
        else:
            rows = [{"成交总额 (GMV)": 305000.0, "订单数": 512}]
            cols = ["成交总额 (GMV)", "订单数"]
        return {
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "truncated": False,
            "elapsed_ms": 12,
        }


def _build_client(monkeypatch: Any) -> tuple[TestClient, _FakeDbManager, _FakeQueryExecutor]:
    fake_db = _FakeDbManager()
    fake_exec = _FakeQueryExecutor()
    scope = KnowledgeBaseScope(
        id="retail_demo",
        name="全渠道零售经营数据",
        description="演示数据集",
        dialect="postgres",
        schema_name="dw",
        datasource_kind="local_dw",
        allowed_tables={"fact_orders"},
        owner_id="user_admin",
        visibility="public",
    )

    async def _fake_get_scope(self: MetadataRepository, kb_id: str) -> KnowledgeBaseScope | None:
        return scope if kb_id == "retail_demo" else None

    monkeypatch.setattr(MetadataRepository, "get_knowledge_base_scope", _fake_get_scope)
    monkeypatch.setattr(
        reports_router_mod,
        "resolve_query_executor",
        lambda _scope, _sess, _settings: fake_exec,
    )

    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: fake_db
    app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    app.dependency_overrides[get_llm] = lambda: _BoomLLM()
    return TestClient(app, raise_server_exceptions=False), fake_db, fake_exec


def test_saved_reports_crud_and_zero_llm_refresh(monkeypatch: Any) -> None:
    client, _db, fake_exec = _build_client(monkeypatch)

    payload = {
        "knowledge_base_id": "retail_demo",
        "title": "月度销售经营总览",
        "subtitle": "零模型刷新演示",
        "scope_note": "口径说明：仅统计已支付订单",
        "executive_summary": "整体稳步增长。",
        "key_findings": ["11月 GMV 环比增长 54%"],
        "recommendations": ["继续加大 12 月促销"],
        "sections": [
            {
                "id": "sec_kpi",
                "title": "核心经营指标",
                "kind": "kpi",
                "question": "统计总 GMV 和订单数",
                "sql": "SELECT SUM(gmv) AS gmv, COUNT(*) AS orders FROM fact_orders",
                "status": "done",
                "columns": ["成交总额 (GMV)", "订单数"],
                "rows": [{"成交总额 (GMV)": 100.0, "订单数": 1}],
                "kpis": [{"label": "成交总额 (GMV)", "value": "100.0", "numeric": 100.0}],
            },
            {
                "id": "sec_trend",
                "title": "月度 GMV 趋势",
                "kind": "chart",
                "question": "按月统计 GMV",
                "sql": "SELECT month, SUM(gmv) AS gmv FROM fact_orders GROUP BY month ORDER BY month",
                "status": "done",
                "columns": ["month", "gmv"],
                "rows": [{"month": "2026-10", "gmv": 50.0}],
            },
            {
                "id": "sec_unsafe",
                "title": "恶意篡改 SQL 卡片",
                "kind": "chart",
                "question": "非法语句校验",
                "sql": "DELETE FROM fact_orders",
                "status": "done",
            },
        ],
    }

    create_resp = client.post("/api/reports", json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    report_id = created["id"]
    assert created["knowledge_base_id"] == "retail_demo"
    assert created["report"]["saved_report_id"] == report_id
    assert created["report"]["kb_name"] == "全渠道零售经营数据"

    list_resp = client.get("/api/reports")
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["id"] == report_id
    assert items[0]["section_count"] == 3

    detail_resp = client.get(f"/api/reports/{report_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["report"]["title"] == "月度销售经营总览"

    refresh_resp = client.post(f"/api/reports/{report_id}/refresh")
    assert refresh_resp.status_code == 200
    refreshed = refresh_resp.json()
    assert refreshed["refresh_elapsed_ms"] >= 1
    sections = refreshed["report"]["sections"]

    # KPI card refreshed from fake executor with 0 LLM calls
    assert sections[0]["status"] == "done"
    assert sections[0]["kpis"][0]["label"] == "成交总额 (GMV)"
    assert sections[0]["kpis"][0]["raw_value"] == 305000.0
    assert sections[0]["kpis"][0]["value"] == "305,000"
    assert "LIMIT 1001" in sections[0]["sql"]

    # Chart card refreshed and rebuilt ECharts option deterministically
    assert sections[1]["status"] == "done"
    assert sections[1]["row_count"] == 2
    assert sections[1]["chart"]["chart_type"] == "line"

    # Tampered DML card isolated and rejected by sql_guard without crashing refresh
    assert sections[2]["status"] == "error"
    assert sections[2]["error"]
    assert len(fake_exec.executed_sqls) == 2

    delete_resp = client.delete(f"/api/reports/{report_id}")
    assert delete_resp.status_code == 200
    assert client.get(f"/api/reports/{report_id}").status_code == 404


def test_saved_reports_404_and_kb_guard(monkeypatch: Any) -> None:
    client, _db, _exec = _build_client(monkeypatch)

    assert client.get("/api/reports/missing").status_code == 404
    assert client.post("/api/reports/missing/refresh").status_code == 404
    assert client.delete("/api/reports/missing").status_code == 404

    bad_create = client.post(
        "/api/reports",
        json={"knowledge_base_id": "non_existent_kb", "title": "测试", "sections": []},
    )
    assert bad_create.status_code == 404


def test_saved_autonomous_report_refresh_computes_diff(monkeypatch: Any) -> None:
    client, _db, _exec = _build_client(monkeypatch)
    save_resp = client.post(
        "/api/reports",
        json={
            "knowledge_base_id": "retail_demo",
            "report_kind": "autonomous_diagnosis",
            "title": "零售自主体检档案",
            "anomalies": ["旧异动信号"],
            "hypotheses": [
                {"id": "hyp_1", "hypothesis": "渠道异常", "verdict": "confirmed", "evidence_summary": "已核验"}
            ],
            "action_items": [
                {"priority": "P0", "title": "止血", "target": "抖音", "rationale": "高退款", "expected_impact": "降损"}
            ],
            "sections": [
                {
                    "id": "kpi_1",
                    "title": "核心KPI",
                    "kind": "kpi",
                    "span": "full",
                    "sub_query": "汇总GMV",
                    "status": "done",
                    "sql": "SELECT SUM(gmv) AS gmv FROM fact_orders",
                    "kpis": [{"key": "gmv", "label": "成交总额 (GMV)", "value": "200,000", "raw_value": 200000.0}],
                },
                {
                    "id": "trend_1",
                    "title": "月度趋势",
                    "kind": "chart",
                    "span": "full",
                    "sub_query": "按月趋势",
                    "status": "done",
                    "sql": "SELECT month, gmv FROM fact_orders",
                },
            ],
        },
    )
    assert save_resp.status_code == 201
    report_id = save_resp.json()["id"]

    list_items = client.get("/api/reports").json()
    assert list_items[0]["report_kind"] == "autonomous_diagnosis"

    refresh_resp = client.post(f"/api/reports/{report_id}/refresh")
    assert refresh_resp.status_code == 200
    rep = refresh_resp.json()["report"]
    assert rep["report_kind"] == "autonomous_diagnosis"
    assert rep["hypotheses"][0]["verdict"] == "confirmed"
    assert rep["action_items"][0]["priority"] == "P0"
    assert rep["refresh_diff"]["kpi_deltas"][0]["delta"] == 105000.0
    assert rep["refresh_diff"]["resolved_anomalies"] == ["旧异动信号"]
