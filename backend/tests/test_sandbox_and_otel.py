"""Tests for controlled Python sandbox modeling agent and OpenTelemetry tracing waterfall."""

import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from metric_pilot.agents.python_agent import needs_python_modeling, run_python_analysis_agent
from metric_pilot.analytics.python_sandbox import (
    SandboxSecurityError,
    execute_python_sandbox,
    validate_sandbox_code,
)
from metric_pilot.api.dependencies import get_app_settings, get_current_user
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.observability.tracing import (
    current_trace_id,
    ensure_test_tracing_ready,
    trace_ring_store,
    traced_span,
)
from metric_pilot.security.auth import CurrentUser


def test_validate_sandbox_code_allowlist_and_blocks():
    # Allowed scientific code
    validate_sandbox_code(
        "import math\nimport numpy as np\nRESULT = {'mean': float(np.mean([1, 2, 3]))}"
    )

    for bad_code in (
        "import os\nos.listdir('.')",
        "import subprocess\nsubprocess.run(['whoami'])",
        "from pathlib import Path\nPath('.').read_text()",
        "open('/etc/passwd').read()",
        "eval('1+1')",
        "x = ().__class__.__base__.__subclasses__()",
        "from . import secret",
    ):
        with pytest.raises(SandboxSecurityError):
            validate_sandbox_code(bad_code)


def test_execute_python_sandbox_models_and_validates_chart():
    datasets = [
        {
            "sub_query": "2025月度GMV",
            "columns": ["month", "gmv", "orders"],
            "rows": [
                {"month": "2025-01", "gmv": 100, "orders": 10},
                {"month": "2025-02", "gmv": 120, "orders": 12},
                {"month": "2025-03", "gmv": 140, "orders": 14},
                {"month": "2025-04", "gmv": 160, "orders": 16},
            ],
        }
    ]
    code = """
ys = [r["gmv"] for r in ROWS]
os_cnt = [r["orders"] for r in ROWS]
fc = linear_forecast(ys, horizon=2)
corr = pearson_corr(os_cnt, ys)
km = kmeans_cluster([[r["gmv"], r["orders"]] for r in ROWS], k=2)
tt = welch_ttest([10, 11, 12, 11.5], [20, 21, 19.5, 22])
print("forecast ready:", fc["forecast"])
RESULT = {
    "forecast_next_2": fc["forecast"],
    "r2": fc["r2"],
    "corr_r": corr["r"],
    "clusters": km["counts"],
    "ttest_sig": tt["significant_95"],
}
RESULT_TABLE = {
    "columns": ["step", "pred_gmv"],
    "rows": [{"step": "2025-05", "pred_gmv": fc["forecast"][0]}, {"step": "2025-06", "pred_gmv": fc["forecast"][1]}],
}
CHART_OPTION = {
    "xAxis": {"type": "category", "data": ["01", "02", "03", "04", "05*", "06*"]},
    "yAxis": {"type": "value"},
    "series": [{"type": "line", "name": "GMV预测", "data": ys + fc["forecast"]}],
}
"""
    res = execute_python_sandbox(code, datasets, timeout_seconds=10)
    assert res["ok"] is True, res.get("error")
    assert res["summary"]["forecast_next_2"] == [180.0, 200.0]
    assert res["summary"]["r2"] == 1.0
    assert res["summary"]["corr_r"] == 1.0
    assert res["summary"]["ttest_sig"] is True
    assert sum(res["summary"]["clusters"].values()) == 4
    assert res["table"]["rows"][0]["pred_gmv"] == 180.0
    assert res["chart_option"] is not None
    assert "forecast ready" in res["stdout"]


def test_execute_python_sandbox_isolates_env_and_timeout_and_xss():
    os.environ["METRICPILOT_TOP_SECRET_TEST"] = "should-not-leak"
    try:
        # Cannot even import os
        blocked = execute_python_sandbox(
            "import os\nRESULT = {'k': os.environ.get('METRICPILOT_TOP_SECRET_TEST')}",
            [],
        )
        assert blocked["ok"] is False
        assert "禁止导入" in str(blocked["error"])
    finally:
        os.environ.pop("METRICPILOT_TOP_SECRET_TEST", None)

    # Timeout kill
    timed = execute_python_sandbox("while True:\n    pass", [], timeout_seconds=1)
    assert timed["ok"] is False
    assert "超时" in str(timed["error"])

    # XSS in CHART_OPTION rejected cleanly while numeric RESULT survives
    xss_res = execute_python_sandbox(
        'RESULT = {"val": 42}\nCHART_OPTION = {"tooltip": {"formatter": "javascript:alert(1)"}, "series": [{"type": "bar", "data": [1]}]}',
        [{"columns": ["a"], "rows": [{"a": 1}]}],
    )
    assert xss_res["ok"] is True
    assert xss_res["summary"] == {"val": 42}
    assert xss_res["chart_option"] is None


def test_needs_python_modeling_detector():
    assert needs_python_modeling("预测未来3个月GMV走势") is True
    assert needs_python_modeling("分析客单价和退款率的相关性") is True
    assert needs_python_modeling("对客户做 RFM 分群与 KMeans 聚类") is True
    assert needs_python_modeling("对比活动前后订单金额做显著性检验 / t检验") is True
    assert needs_python_modeling("2025年各渠道总GMV是多少") is False


@pytest.mark.asyncio
async def test_run_python_analysis_agent_retries_and_emits_events():
    bad_plan = json.dumps(
        {"code": "import os\nRESULT = {}", "explanation": "bad", "chart_title": "bad"}
    )
    good_plan = json.dumps(
        {
            "code": (
                "fc = linear_forecast([r['gmv'] for r in ROWS], horizon=2)\n"
                "RESULT = {'forecast': fc['forecast']}\n"
                "CHART_OPTION = {'xAxis': {'type': 'category', 'data': ['M1','M2','M3','M4*','M5*']}, "
                "'yAxis': {'type': 'value'}, 'series': [{'type': 'line', 'data': [10,20,30] + fc['forecast']}]}"
            ),
            "explanation": "线性趋势外推预测未来2期",
            "chart_title": "GMV 预测曲线",
        }
    )

    fake_llm = SimpleNamespace(
        ainvoke=AsyncMock(
            side_effect=[
                SimpleNamespace(content=bad_plan),
                SimpleNamespace(content=good_plan),
            ]
        )
    )
    events: list[dict] = []
    out = await run_python_analysis_agent(
        "预测未来2期GMV",
        [
            {
                "sub_query": "历史GMV",
                "columns": ["month", "gmv"],
                "rows": [
                    {"month": "M1", "gmv": 10},
                    {"month": "M2", "gmv": 20},
                    {"month": "M3", "gmv": 30},
                ],
            }
        ],
        fake_llm,
        events.append,
        timeout_seconds=10,
    )
    assert fake_llm.ainvoke.await_count == 2
    py_evts = [e for e in events if e.get("type") == "python_code"]
    assert len(py_evts) == 1
    assert py_evts[0]["status"] == "ok"
    assert py_evts[0]["summary"]["forecast"] == [40.0, 50.0]
    assert out["chart_spec"]["is_dynamic"] is True


def test_otel_tracing_ring_store_and_admin_traces_endpoint():
    ensure_test_tracing_ready()
    trace_ring_store.clear()

    with traced_span(
        "chat.stream",
        attributes={
            "mp.agent": "api",
            "mp.user": "admin",
            "mp.kb_id": "retail_demo",
            "mp.mode": "auto",
            "mp.query": "测试链路",
        },
    ):
        tid = current_trace_id()
        assert len(tid) == 32
        with traced_span("agent.supervisor", attributes={"mp.agent": "supervisor"}):
            time.sleep(0.005)
        with traced_span("agent.sql_runner", attributes={"mp.agent": "sql_agent"}):
            with pytest.raises(RuntimeError):
                with traced_span("sql.execute", attributes={"mp.agent": "sql_agent"}):
                    raise RuntimeError("boom")

    app = create_app()
    app.dependency_overrides[get_app_settings] = lambda: Settings(otel_enabled=True)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id="u_admin", username="admin", display_name="Admin", role="admin"
    )
    client = TestClient(app, raise_server_exceptions=True)

    r_list = client.get("/api/admin/traces?limit=10")
    assert r_list.status_code == 200
    body = r_list.json()
    assert body["otel_enabled"] is True
    tr = next((t for t in body["traces"] if t["trace_id"] == tid), None)
    assert tr is not None
    assert tr["status"] == "error"
    assert tr["span_count"] == 4
    span_names = {s["name"] for s in tr["spans"]}
    assert {"chat.stream", "agent.supervisor", "agent.sql_runner", "sql.execute"} <= span_names

    r_det = client.get(f"/api/admin/traces/{tid}")
    assert r_det.status_code == 200
    assert r_det.json()["trace_id"] == tid
    assert client.get("/api/admin/traces/nonexistent").status_code == 404
