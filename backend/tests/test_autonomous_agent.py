"""Tests for the Autonomous Data Analyst Agent (5-stage loop, anomaly scan, and API integration)."""

import json
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from test_api_smoke import TEST_ADMIN, FakeDbManager, FakeMetadataRepo, _collect_sse
from test_mcp_security_and_client import FakeMcpClient

from metric_pilot.agents.autonomous_agent import (
    _scan_deterministic_anomalies,
    run_autonomous_diagnosis,
)
from metric_pilot.agents.orchestrator import build_orchestrator_graph
from metric_pilot.agents.sql_agent import _parse_json_object
from metric_pilot.analytics.diagnostics import (
    compute_diagnosis_diff,
    scan_deterministic_anomalies,
    verify_diagnosis_fidelity,
)
from metric_pilot.api.dependencies import (
    get_current_user,
    get_db_manager,
    get_fast_llm,
    get_llm,
    get_mcp_client,
    get_metadata_repository,
    get_orchestrator_graph,
    get_sql_runner,
)
from metric_pilot.api.main import create_app
from metric_pilot.scripts.eval_autonomous import score_autonomous_report


class _QueueLLM:
    def __init__(self, responses: list[str | dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        del messages
        item = self._responses[self.calls]
        self.calls += 1
        content = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return AIMessage(content=content)


def _fake_sql_runner():
    queries_run: list[str] = []

    async def _run(sub_query: str, state: Any, writer: Any) -> dict[str, Any]:
        del state
        queries_run.append(sub_query)
        writer({"type": "agent_step", "agent": "sql_agent", "step": "执行SQL", "status": "done"})

        if "KPI" in sub_query or "汇总" in sub_query:
            return {
                "sub_query": sub_query,
                "sql": "SELECT SUM(gmv) AS gmv, ROUND(SUM(refund_amount)/SUM(gmv)*100, 2) AS refund_rate FROM fact_orders",
                "explanation": "汇总核心KPI",
                "columns": ["gmv", "refund_rate"],
                "rows": [{"gmv": 1668761.96, "refund_rate": 3.5}],
                "row_count": 1,
                "truncated": False,
            }
        if "月" in sub_query or "趋势" in sub_query:
            return {
                "sub_query": sub_query,
                "sql": "SELECT month, gmv FROM monthly_gmv",
                "explanation": "按月统计GMV",
                "columns": ["month", "gmv"],
                "rows": [
                    {"month": "2025-01", "gmv": 135000.0},
                    {"month": "2025-02", "gmv": 130000.0},
                    {"month": "2025-03", "gmv": 95835.95},
                    {"month": "2025-04", "gmv": 131121.3},
                ],
                "row_count": 4,
                "truncated": False,
            }
        return {
            "sub_query": sub_query,
            "sql": "SELECT channel_name, gmv, refund_rate FROM channel_stats",
            "explanation": "按渠道统计GMV与退款率",
            "columns": ["channel_name", "gmv", "refund_rate"],
            "rows": [
                {"channel_name": "天猫旗舰店", "gmv": 520000.0, "refund_rate": 2.1},
                {"channel_name": "抖音直播间", "gmv": 340016.62, "refund_rate": 11.4},
                {"channel_name": "京东自营旗舰店", "gmv": 280000.0, "refund_rate": 2.4},
            ],
            "row_count": 3,
            "truncated": False,
        }

    return _run, queries_run


def test_scan_deterministic_anomalies_detects_drop_and_refund_outlier():
    sections = [
        {
            "id": "macro_trend",
            "title": "月度销售趋势",
            "status": "done",
            "columns": ["month", "gmv"],
            "rows": [
                {"month": "2025-02", "gmv": 130000.0},
                {"month": "2025-03", "gmv": 95000.0},
            ],
            "analytics_summary": {
                "time_series": {
                    "metrics": {
                        "gmv": {
                            "anomalies": [
                                {
                                    "period": "2025-03",
                                    "kind": "drop",
                                    "pct_change": -26.9,
                                    "current": 95000.0,
                                    "previous": 130000.0,
                                }
                            ]
                        }
                    }
                }
            },
        },
        {
            "id": "macro_dim",
            "title": "渠道结构对比",
            "status": "done",
            "columns": ["channel_name", "gmv", "refund_rate"],
            "rows": [
                {"channel_name": "天猫旗舰店", "gmv": 520000.0, "refund_rate": 2.1},
                {"channel_name": "抖音直播间", "gmv": 340016.62, "refund_rate": 11.4},
                {"channel_name": "京东自营旗舰店", "gmv": 280000.0, "refund_rate": 2.4},
            ],
            "analytics_summary": {},
        },
    ]

    signals = _scan_deterministic_anomalies(sections)
    joined = "\n".join(signals)
    assert "2025-03" in joined
    assert "-26.9%" in joined
    assert "抖音直播间" in joined
    assert "11.40" in joined


async def test_run_autonomous_diagnosis_executes_5_stage_loop():
    events: list[dict[str, Any]] = []
    fast_llm = _QueueLLM(
        [
            {
                "title": "零售经营体检报告",
                "subtitle": "自动摸底与诊断",
                "scope_note": "2025-01-01 ~ 2025-12-31",
                "sections": [
                    {"id": "macro_kpi", "title": "全局核心KPI", "kind": "kpi", "span": "full", "sub_query": "汇总核心KPI"},
                    {"id": "macro_trend", "title": "月度趋势扫描", "kind": "chart", "span": "full", "sub_query": "按月查看GMV趋势"},
                    {"id": "macro_dim", "title": "渠道异常对比", "kind": "chart", "span": "half", "sub_query": "按渠道统计GMV与退款率"},
                ],
            }
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "anomalies_noticed": ["2025-03 GMV 环比下跌 26.3%", "抖音直播间退款率达 11.4%"],
                "hypotheses": [
                    {
                        "id": "hyp_1",
                        "hypothesis": "3月下跌主要由抖音直播间高退款与音频品类收缩引起",
                        "rationale": "摸底卡片显示抖音直播间退款率显著高于均值",
                        "card_title": "3月渠道退款下钻验证",
                        "card_kind": "chart",
                        "drill_down_query": "按渠道统计2025年3月GMV和退款率",
                    }
                ],
            },
            {
                "executive_summary": "2025年累计GMV 1,668,761.96元，但3月出现显著低谷且抖音直播间退款率偏高。",
                "hypotheses": [
                    {
                        "id": "hyp_1",
                        "hypothesis": "3月下跌主要由抖音直播间高退款与音频品类收缩引起",
                        "verdict": "confirmed",
                        "evidence_section_id": "drill_hyp_1",
                        "evidence_summary": "下钻数据证实抖音直播间退款率高达 11.4%，显著拖累净销售。",
                    }
                ],
                "key_findings": ["2025-03 GMV 下滑至 95,835.95 元", "抖音直播间退款率 11.4%"],
                "action_items": [
                    {
                        "priority": "P0",
                        "title": "治理直播渠道售后品控",
                        "target": "抖音直播间",
                        "rationale": "退款率 11.4% 显著高于大盘 3.5%",
                        "expected_impact": "预计可回收净销售额并降低履约损耗",
                    }
                ],
                "follow_up_suggestions": ["拆解抖音直播间各商品品类的退款率"],
            },
        ]
    )
    runner, queries_run = _fake_sql_runner()
    runtime = SimpleNamespace(
        stream_writer=events.append,
        context={"llm": strong_llm, "fast_llm": fast_llm, "sql_runner": runner},
    )
    state = {
        "query": "",
        "knowledge_base_id": "retail_demo",
        "knowledge_base_name": "全渠道零售经营数据",
        "catalog_summary": '{"tables": ["fact_orders"]}',
    }

    out = await run_autonomous_diagnosis(state, runtime)

    assert len(queries_run) == 4  # 3 macro + 1 drilldown
    blueprints = [e for e in events if e.get("type") == "report_blueprint"]
    assert len(blueprints) == 1
    assert blueprints[0]["report_kind"] == "autonomous_diagnosis"

    completes = [e for e in events if e.get("type") == "report_complete"]
    assert len(completes) == 1
    assert completes[0]["hypotheses"][0]["verdict"] == "confirmed"
    assert completes[0]["action_items"][0]["priority"] == "P0"
    assert out["report_payload"]["report_kind"] == "autonomous_diagnosis"
    assert len(out["report_payload"]["sections"]) == 4

    step_events = [e for e in events if e.get("type") == "agent_step"]
    running_keys = {
        (e.get("agent"), e.get("step"), e.get("sub_query") or "")
        for e in step_events
        if e.get("status") == "running"
    }
    finished_keys = {
        (e.get("agent"), e.get("step"), e.get("sub_query") or "")
        for e in step_events
        if e.get("status") in {"done", "error"}
    }
    assert running_keys
    assert running_keys.issubset(finished_keys)


async def test_run_autonomous_diagnosis_survives_hypothesizer_failure():
    events: list[dict[str, Any]] = []
    fast_llm = _QueueLLM(
        [
            {
                "title": "零售体检",
                "sections": [
                    {"id": "m1", "title": "KPI", "kind": "kpi", "span": "full", "sub_query": "汇总核心KPI"},
                ],
            }
        ]
    )
    strong_llm = _QueueLLM(
        [
            "not valid json",  # hypothesizer fails gracefully
            {
                "executive_summary": "已完成基础大盘摸底。",
                "hypotheses": [],
                "key_findings": ["GMV 1,668,761.96 元"],
                "action_items": [
                    {
                        "priority": "P1",
                        "title": "补充细分维度排查",
                        "target": "核心渠道",
                        "rationale": "基础盘面稳定",
                        "expected_impact": "发现增量机会",
                    }
                ],
                "follow_up_suggestions": [],
            },
        ]
    )
    runner, queries_run = _fake_sql_runner()
    runtime = SimpleNamespace(
        stream_writer=events.append,
        context={"llm": strong_llm, "fast_llm": fast_llm, "sql_runner": runner},
    )
    out = await run_autonomous_diagnosis(
        {
            "query": "",
            "knowledge_base_id": "retail_demo",
            "knowledge_base_name": "全渠道零售经营数据",
            "catalog_summary": "{}",
        },
        runtime,
    )

    assert len(queries_run) == 1
    completes = [e for e in events if e.get("type") == "report_complete"]
    assert len(completes) == 1
    assert out["report_payload"]["action_items"][0]["priority"] == "P1"


def test_api_chat_autonomous_mode_with_empty_query_and_persistence():
    test_app = create_app()
    repo = FakeMetadataRepo()
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    fast_llm = _QueueLLM(
        [
            {
                "title": "全渠道零售自主诊断",
                "sections": [
                    {"id": "macro_kpi", "title": "核心KPI", "kind": "kpi", "span": "full", "sub_query": "汇总核心KPI"},
                    {"id": "macro_dim", "title": "渠道表现", "kind": "chart", "span": "half", "sub_query": "按渠道统计GMV与退款率"},
                ],
            }
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "anomalies_noticed": ["抖音直播间退款率 11.4%"],
                "hypotheses": [
                    {
                        "id": "hyp_1",
                        "hypothesis": "抖音直播间存在异常高退款",
                        "rationale": "渠道退款率高于均值",
                        "card_title": "抖音渠道月度退款率",
                        "card_kind": "chart",
                        "drill_down_query": "按月统计抖音直播间退款率",
                    }
                ],
            },
            {
                "executive_summary": "诊断发现抖音直播间退款率高达 11.4%。",
                "hypotheses": [
                    {
                        "id": "hyp_1",
                        "hypothesis": "抖音直播间存在异常高退款",
                        "verdict": "confirmed",
                        "evidence_section_id": "drill_hyp_1",
                        "evidence_summary": "实测退款率 11.4%，高于其他渠道 4 倍以上。",
                    }
                ],
                "key_findings": ["抖音直播间退款率 11.4%"],
                "action_items": [
                    {
                        "priority": "P0",
                        "title": "排查直播间高退款SKU",
                        "target": "抖音直播间",
                        "rationale": "退款率 11.4%",
                        "expected_impact": "降低退款率",
                    }
                ],
                "follow_up_suggestions": ["查看抖音渠道退款最高商品"],
            },
        ]
    )
    runner, _ = _fake_sql_runner()

    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: repo
    test_app.dependency_overrides[get_orchestrator_graph] = lambda: graph
    test_app.dependency_overrides[get_sql_runner] = lambda: runner
    test_app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()
    test_app.dependency_overrides[get_llm] = lambda: strong_llm
    test_app.dependency_overrides[get_fast_llm] = lambda: fast_llm

    try:
        with TestClient(test_app) as client:
            frames = _collect_sse(
                client,
                {
                    "query": "",
                    "knowledge_base_id": "retail_demo",
                    "session_id": "sess_auto_1",
                    "mode": "autonomous",
                },
            )
            types = [f.get("type") for f in frames]
            assert "report_blueprint" in types
            assert "report_complete" in types
            assert types[-1] == "done"

            assistant_msgs = [m for m in repo.appended_messages if m["role"] == "assistant"]
            assert assistant_msgs
            rep = assistant_msgs[-1]["payload"]["report"]
            assert rep["report_kind"] == "autonomous_diagnosis"
            assert rep["hypotheses"][0]["verdict"] == "confirmed"
            assert rep["action_items"][0]["priority"] == "P0"
    finally:
        test_app.dependency_overrides.clear()


def test_diagnostics_iqr_pareto_attribution_and_fidelity():
    sections = [
        {
            "id": "macro_kpi",
            "title": "全局KPI",
            "kind": "kpi",
            "status": "done",
            "kpis": [
                {"key": "gmv", "label": "GMV", "value": "1,668,761.96", "raw_value": 1668761.96},
            ],
            "rows": [{"gmv": 1668761.96}],
            "columns": ["gmv"],
        },
        {
            "id": "channel_month",
            "title": "渠道月度对比",
            "status": "done",
            "columns": ["channel_name", "month", "gmv"],
            "rows": [
                {"channel_name": "抖音直播间", "month": "2025-02", "gmv": 28690.6},
                {"channel_name": "天猫旗舰店", "month": "2025-02", "gmv": 39446.7},
                {"channel_name": "抖音直播间", "month": "2025-03", "gmv": 8794.93},
                {"channel_name": "天猫旗舰店", "month": "2025-03", "gmv": 33266.82},
            ],
        },
        {
            "id": "refund_pareto",
            "title": "退款渠道品类",
            "status": "done",
            "columns": ["channel_name", "refund_amount", "refund_rate"],
            "rows": [
                {"channel_name": "抖音直播间", "refund_amount": 2752.35, "refund_rate": 39.71},
                {"channel_name": "天猫旗舰店", "refund_amount": 1975.62, "refund_rate": 11.76},
                {"channel_name": "微信小程序", "refund_amount": 649.0, "refund_rate": 3.1},
                {"channel_name": "京东自营", "refund_amount": 473.1, "refund_rate": 2.9},
                {"channel_name": "自营城市店", "refund_amount": 110.0, "refund_rate": 1.2},
            ],
        },
    ]

    signals = scan_deterministic_anomalies(sections)
    joined = "\n".join(signals)
    assert "归因拆解" in joined
    assert "帕累托集中" in joined
    assert "Z=" in joined

    good_diag = {
        "executive_summary": "2025年GMV为 1,668,761.96，抖音直播间退款率达 39.71%。",
        "hypotheses": [{"evidence_summary": "退款金额为 2,752.35。"}],
        "key_findings": ["天猫旗舰店退款额 1,975.62。"],
        "action_items": [{"rationale": "3月抖音GMV降至 8,794.93。"}],
    }
    good_stats = verify_diagnosis_fidelity(good_diag, sections)
    assert good_stats["fidelity_score"] == 100.0
    assert good_stats["checked_numbers"] >= 5

    bad_diag = {
        "executive_summary": "GMV暴涨到 9,999,888.00，退款率高达 88.88%。",
        "hypotheses": [],
        "key_findings": [],
        "action_items": [],
    }
    bad_stats = verify_diagnosis_fidelity(bad_diag, sections)
    assert bad_stats["fidelity_score"] == 0.0
    assert len(bad_stats["unverified_numbers"]) == 2


async def test_run_autonomous_diagnosis_triggers_reflection_round():
    events: list[dict[str, Any]] = []
    fast_llm = _QueueLLM(
        [
            {
                "title": "零售体检",
                "sections": [
                    {"id": "macro_kpi", "title": "全局KPI", "kind": "kpi", "span": "full", "sub_query": "汇总核心KPI"},
                    {"id": "macro_dim", "title": "渠道对比", "kind": "chart", "span": "half", "sub_query": "按渠道统计GMV与退款率"},
                ],
            },
            {
                "should_deepen": True,
                "reason": "检测到 39.71% 超高退款率，需继续追踪到具体商品 SKU",
                "follow_up_cards": [
                    {
                        "id": "reflect_1",
                        "hypothesis": "高退款集中在个别音频设备 SKU",
                        "rationale": "深挖音频设备单品表现",
                        "card_title": "3月高退款商品 SKU Top 10",
                        "card_kind": "chart",
                        "drill_down_query": "查询2025年3月抖音直播间退款最高的SKU",
                    }
                ],
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "anomalies_noticed": ["3月退款异常"],
                "hypotheses": [
                    {
                        "id": "hyp_1",
                        "hypothesis": "抖音渠道退款率异常飙升",
                        "rationale": "退款率明显高于均值",
                        "card_title": "3月渠道退款下钻",
                        "card_kind": "chart",
                        "drill_down_query": "查询2025年3月各渠道退款金额与退款率",
                    }
                ],
            },
            {
                "executive_summary": "抖音直播间3月退款率 39.71%，GMV 为 1,668,761.96。",
                "hypotheses": [
                    {
                        "id": "hyp_1",
                        "hypothesis": "抖音渠道退款率异常飙升",
                        "verdict": "confirmed",
                        "evidence_section_id": "drill_hyp_1",
                        "evidence_summary": "退款率达 39.71%。",
                    }
                ],
                "key_findings": ["3月抖音直播间退款率 39.71%"],
                "action_items": [
                    {
                        "priority": "P0",
                        "title": "治理高退款音频SKU",
                        "target": "抖音直播间",
                        "rationale": "退款率 39.71%",
                        "expected_impact": "降低售后损失",
                    }
                ],
                "follow_up_suggestions": [],
            },
        ]
    )

    async def _reflection_sql_runner(sub_query: str, state: Any, writer: Any) -> dict[str, Any]:
        del state
        writer({"type": "agent_step", "agent": "sql_agent", "step": "执行SQL", "status": "done"})
        if "KPI" in sub_query:
            return {
                "sub_query": sub_query,
                "sql": "SELECT 1668761.96 AS gmv",
                "columns": ["gmv"],
                "rows": [{"gmv": 1668761.96}],
                "row_count": 1,
                "truncated": False,
            }
        if "退款" in sub_query and "SKU" not in sub_query:
            return {
                "sub_query": sub_query,
                "sql": "SELECT channel_name, refund_amount, refund_rate FROM fact_orders",
                "columns": ["channel_name", "refund_amount", "refund_rate"],
                "rows": [
                    {"channel_name": "抖音直播间", "refund_amount": 2752.35, "refund_rate": 39.71},
                    {"channel_name": "天猫旗舰店", "refund_amount": 1975.62, "refund_rate": 11.76},
                    {"channel_name": "京东自营", "refund_amount": 473.1, "refund_rate": 2.4},
                ],
                "row_count": 3,
                "truncated": False,
            }
        return {
            "sub_query": sub_query,
            "sql": "SELECT sku_name, refund_amount, refund_rate FROM fact_orders",
            "columns": ["sku_name", "refund_amount", "refund_rate"],
            "rows": [
                {"sku_name": "声境 AirPro 降噪耳机", "refund_amount": 2100.0, "refund_rate": 42.0},
                {"sku_name": "声境 Studio 音箱", "refund_amount": 652.35, "refund_rate": 21.0},
            ],
            "row_count": 2,
            "truncated": False,
        }

    runtime = SimpleNamespace(
        stream_writer=events.append,
        context={"llm": strong_llm, "fast_llm": fast_llm, "sql_runner": _reflection_sql_runner},
    )
    out = await run_autonomous_diagnosis(
        {
            "query": "",
            "knowledge_base_id": "retail_demo",
            "knowledge_base_name": "全渠道零售经营数据",
            "catalog_summary": '{"tables": ["fact_orders"]}',
        },
        runtime,
    )

    event_types = [e.get("type") for e in events]
    assert "report_anomalies" in event_types
    rep = out["report_payload"]
    assert rep["reflection_count"] == 1
    assert any(s.get("stage") == "reflection" for s in rep["sections"])
    assert rep["verification_stats"]["fidelity_score"] == 100.0

    step_events = [e for e in events if e.get("type") == "agent_step"]
    running_keys = {
        (e.get("agent"), e.get("step"), e.get("sub_query") or "")
        for e in step_events
        if e.get("status") == "running"
    }
    finished_keys = {
        (e.get("agent"), e.get("step"), e.get("sub_query") or "")
        for e in step_events
        if e.get("status") in {"done", "error"}
    }
    assert running_keys.issubset(finished_keys)


def test_compute_diagnosis_diff_and_autonomous_benchmark_scorer():
    prev = {
        "last_refreshed_at": "2025-12-01T00:00:00Z",
        "anomalies": ["旧异常A", "持续异常B"],
        "sections": [
            {
                "kind": "kpi",
                "kpis": [
                    {"key": "gmv", "label": "GMV", "value": "100.00", "raw_value": 100.0},
                ],
            }
        ],
    }
    refreshed = [
        {
            "kind": "kpi",
            "kpis": [
                {"key": "gmv", "label": "GMV", "value": "125.00", "raw_value": 125.0},
            ],
        }
    ]
    diff = compute_diagnosis_diff(prev, refreshed, ["持续异常B", "新异常C"])
    assert diff["kpi_deltas"][0]["delta"] == 25.0
    assert diff["kpi_deltas"][0]["delta_pct"] == 25.0
    assert diff["new_anomalies"] == ["新异常C"]
    assert diff["resolved_anomalies"] == ["旧异常A"]
    assert diff["persistent_count"] == 1

    from pathlib import Path

    bench_path = Path(__file__).resolve().parents[2] / "evals" / "autonomous_benchmark.json"
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    assert len(bench["scenarios"]) == 3

    sample_rep = {
        "title": "全渠道零售体检",
        "executive_summary": "2025-03 抖音直播间×音频设备退款异常，2025-11 毛利率 47.49% 最低。",
        "anomalies": ["2025-03 抖音直播间 音频设备"],
        "hypotheses": [{"id": "hyp_1", "verdict": "confirmed", "evidence_summary": "2025-03"}],
        "action_items": [{"priority": "P0", "title": "止血", "target": "抖音直播间", "rationale": "2025-03"}],
        "sections": [
            {"id": "m1", "status": "done", "stage": "macro", "rows": [{"x": 47.49}], "columns": ["x"]},
            {"id": "r1", "status": "done", "stage": "reflection", "rows": [{"y": 10}], "columns": ["y"]},
        ],
        "verification_stats": {"fidelity_score": 100.0, "checked_numbers": 1, "grounded_numbers": 1, "unverified_numbers": []},
    }
    scored = score_autonomous_report(sample_rep, bench["scenarios"][0])
    assert scored["passed"] is True
    assert scored["anomaly_recall_pct"] == 100.0
    assert scored["reflection_cards"] == 1

    # Zero checked_numbers on a non-empty report must fail (closes fallback false-100% loophole)
    zero_checked_rep = {
        **sample_rep,
        "verification_stats": {
            "fidelity_score": 100.0,
            "checked_numbers": 0,
            "grounded_numbers": 0,
            "unverified_numbers": [],
        },
    }
    scored_zero = score_autonomous_report(zero_checked_rep, bench["scenarios"][0])
    assert scored_zero["has_checked_numbers"] is False
    assert scored_zero["passed"] is False


async def test_parse_json_object_repairs_defects_and_synthesizer_retries_once():
    # Repairs trailing comma + raw newline inside string + prose around fenced JSON
    messy = (
        "以下是分析结果：\n"
        "```json\n"
        '{\n  "title": "第一行\n第二行",\n  "items": [1, 2,],\n}\n'
        "```\n完毕。"
    )
    parsed = _parse_json_object(messy)
    assert parsed == {"title": "第一行\n第二行", "items": [1, 2]}

    events: list[dict[str, Any]] = []
    fast_llm = _QueueLLM(
        [
            {
                "title": "零售体检",
                "sections": [
                    {
                        "id": "m1",
                        "title": "KPI",
                        "kind": "kpi",
                        "span": "full",
                        "sub_query": "汇总核心KPI",
                    },
                ],
            }
        ]
    )
    strong_llm = _QueueLLM(
        [
            {"hypotheses": []},  # hypothesizer succeeds with no hypotheses
            '{"executive_summary": "损坏的"JSON 输出',  # synthesizer attempt 1 malformed
            {  # synthesizer attempt 2 succeeds after JSON repair retry
                "executive_summary": "2025年全年GMV达 1,668,761.96 元，整体经营稳健。",
                "hypotheses": [],
                "key_findings": ["全渠道 GMV 为 1,668,761.96 元。"],
                "action_items": [
                    {
                        "priority": "P1",
                        "title": "持续监控利润率",
                        "target": "全渠道",
                        "rationale": "当前总GMV 1,668,761.96 元表现稳定。",
                        "expected_impact": "保持健康毛利水平",
                    }
                ],
                "follow_up_suggestions": [],
            },
        ]
    )
    runner, _ = _fake_sql_runner()
    runtime = SimpleNamespace(
        stream_writer=events.append,
        context={"llm": strong_llm, "fast_llm": fast_llm, "sql_runner": runner},
    )
    out = await run_autonomous_diagnosis(
        {
            "query": "",
            "knowledge_base_id": "retail_demo",
            "knowledge_base_name": "全渠道零售经营数据",
            "catalog_summary": "{}",
        },
        runtime,
    )
    assert strong_llm.calls == 3
    report = out["report_payload"]
    assert "1,668,761.96" in report["executive_summary"]
    assert report["verification_stats"]["checked_numbers"] > 0
    assert report["verification_stats"]["fidelity_score"] == 100.0
