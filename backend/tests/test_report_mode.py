"""Tests for One-Sentence Report Mode: Planner, parallel sections, persistence, and XLSX export."""

import io
import json
from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from openpyxl import load_workbook
from test_api_smoke import TEST_ADMIN, FakeDbManager, FakeMetadataRepo
from test_mcp_security_and_client import FakeMcpClient
from test_orchestrator_multi_agent import QueueLLM, _fake_sql_runner

from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    build_orchestrator_graph,
)
from metric_pilot.api.dependencies import (
    get_current_user,
    get_db_manager,
    get_llm,
    get_mcp_client,
    get_metadata_repository,
    get_orchestrator_graph,
    get_sql_runner,
)
from metric_pilot.api.main import create_app


async def test_orchestrator_report_mode_streams_and_isolates_section_errors():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            # 1. Supervisor returns clarify, but report_mode=True forces report_generation
            {
                "intent": "clarify",
                "rewritten_query": "2025年经营复盘报表",
                "ambiguity_level": "blocking",
                "clarification_question": "您想看什么维度？",
            },
            # 2. Report Planner returns 4 complementary sections
            {
                "title": "2025年全渠道零售经营复盘报表",
                "subtitle": "全年核心指标、月度走势与结构拆解",
                "scope_note": "2025-01-01 至 2025-12-31 全渠道订单",
                "sections": [
                    {
                        "id": "kpi_1",
                        "title": "核心指标",
                        "kind": "kpi",
                        "span": "full",
                        "sub_query": "KPI_QUERY",
                    },
                    {
                        "id": "trend_1",
                        "title": "月度走势",
                        "kind": "chart",
                        "span": "full",
                        "sub_query": "TREND_QUERY",
                    },
                    {
                        "id": "chan_1",
                        "title": "渠道表现",
                        "kind": "chart",
                        "span": "half",
                        "sub_query": "CHANNEL_QUERY",
                    },
                    {
                        "id": "broken_1",
                        "title": "异常卡片",
                        "kind": "table",
                        "span": "half",
                        "sub_query": "FAIL_QUERY",
                    },
                ],
            },
            # 3. Report Synthesizer
            {
                "executive_summary": "2025年全渠道成交总额达 1,668,761.96 元，整体稳步增长。",
                "key_findings": ["11月成交额达到峰值 172,000 元"],
                "recommendations": ["重点优化高退款渠道与音频品类售后质量"],
                "follow_up_suggestions": ["对比3月各渠道退款率", "查看黑金会员复购表现"],
            },
        ]
    )

    async def _custom_runner(
        sub_query: str, state: OrchestratorState, writer: Any
    ) -> dict[str, Any]:
        if sub_query == "FAIL_QUERY":
            raise RuntimeError("模拟单卡取数失败")
        if sub_query == "KPI_QUERY":
            rows = [{"total_gmv": 1668761.96, "order_count": 2460, "gross_margin": 42.35}]
        elif sub_query == "TREND_QUERY":
            rows = [
                {"month": "2025-01", "total_gmv": 137413.79},
                {"month": "2025-02", "total_gmv": 139173.20},
                {"month": "2025-03", "total_gmv": 95835.95},
            ]
        else:
            rows = [
                {"channel_name": "天猫旗舰店", "total_gmv": 520000.0},
                {"channel_name": "抖音直播间", "total_gmv": 310000.0},
            ]
        return {
            "sub_query": sub_query,
            "sql": "SELECT 1",
            "explanation": "查询成功",
            "columns": list(rows[0].keys()),
            "rows": rows,
            "row_count": len(rows),
            "truncated": False,
        }

    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=_custom_runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="帮我拉一份2025年经营复盘报表",
                knowledge_base_id="retail_demo",
                knowledge_base_name="全渠道零售经营数据",
                report_mode=True,
            ),
            config={"configurable": {"thread_id": "t-report-1"}},
            context=ctx,
            stream_mode="custom",
        )
    ]

    blueprints = [e for e in events if e.get("type") == "report_blueprint"]
    sections = [e["section"] for e in events if e.get("type") == "report_section"]
    completes = [e for e in events if e.get("type") == "report_complete"]

    assert len(blueprints) == 1
    assert len(sections) == 4
    assert len(completes) == 1

    # Ensure raw chat sql/result/chart events are not leaked into main DataResultPanel
    assert not any(e.get("type") in {"sql", "result", "chart"} for e in events)

    by_id = {s["id"]: s for s in sections}
    assert by_id["kpi_1"]["status"] == "done"
    assert len(by_id["kpi_1"]["kpis"]) == 3
    assert by_id["kpi_1"]["kpis"][2]["value"] == "42.35%"
    assert by_id["trend_1"]["chart"]["chart_type"] == "line"
    assert by_id["chan_1"]["status"] == "done"
    assert by_id["broken_1"]["status"] == "error"
    assert "模拟单卡取数失败" in by_id["broken_1"]["error"]


def test_api_chat_report_mode_persists_and_exports_xlsx():
    test_app = create_app()
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    repo = FakeMetadataRepo()
    llm = QueueLLM(
        [
            {
                "intent": "report_generation",
                "rewritten_query": "2025年全渠道零售经营复盘报表",
                "ambiguity_level": "clear",
            },
            {
                "title": "2025年度零售经营看板",
                "subtitle": "核心指标与渠道趋势概览",
                "scope_note": "2025全年全渠道",
                "sections": [
                    {
                        "id": "kpi_1",
                        "title": "核心KPI",
                        "kind": "kpi",
                        "span": "full",
                        "sub_query": "2025年核心KPI汇总",
                    },
                    {
                        "id": "trend_1",
                        "title": "月度趋势",
                        "kind": "chart",
                        "span": "full",
                        "sub_query": "2025年按月GMV趋势",
                    },
                ],
            },
            {
                "executive_summary": "2025年整体业绩保持增长，1月至3月成交稳定。",
                "key_findings": ["1-3月累计GMV 3,400 元"],
                "recommendations": ["扩大高毛利渠道投入"],
                "follow_up_suggestions": ["查看各品类毛利表现"],
            },
        ]
    )
    runner, _ = _fake_sql_runner({})

    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: repo
    test_app.dependency_overrides[get_orchestrator_graph] = lambda: graph
    test_app.dependency_overrides[get_sql_runner] = lambda: runner
    test_app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()
    test_app.dependency_overrides[get_llm] = lambda: llm

    try:
        with TestClient(test_app) as client:
            lines: list[str] = []
            with client.stream(
                "POST",
                "/api/chat",
                json={
                    "query": "生成一份2025年零售经营报表",
                    "knowledge_base_id": "retail_demo",
                    "session_id": "sess_report_api",
                    "mode": "report",
                },
            ) as resp:
                assert resp.status_code == 200
                for line in resp.iter_lines():
                    if line.startswith("data: "):
                        lines.append(line[6:])
            frames = [json.loads(line) for line in lines]
            types = [f.get("type") for f in frames]
            assert "report_blueprint" in types
            assert types.count("report_section") == 2
            assert "report_complete" in types
            assert types[-1] == "done"

            asst = [m for m in repo.appended_messages if m["role"] == "assistant"][-1]
            persisted_report = asst["payload"]["report"]
            assert persisted_report["title"] == "2025年度零售经营看板"
            assert len(persisted_report["sections"]) == 2
            assert persisted_report["executive_summary"]

            export_resp = client.post("/api/reports/export-xlsx", json=persisted_report)
            assert export_resp.status_code == 200
            assert (
                export_resp.headers["content-type"]
                == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            wb = load_workbook(io.BytesIO(export_resp.content))
            assert "报表摘要" in wb.sheetnames
            assert "核心KPI" in wb.sheetnames
            assert "月度趋势" in wb.sheetnames
            assert wb["月度趋势"].max_row >= 4
    finally:
        test_app.dependency_overrides.clear()
