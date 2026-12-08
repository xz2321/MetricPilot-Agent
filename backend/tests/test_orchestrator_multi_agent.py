"""Tests for Multi-Agent Orchestrator routing, HITL interrupt/resume, and parallel fan-out."""

import json
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from test_mcp_security_and_client import FakeMcpClient

from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    build_orchestrator_graph,
)


class QueueLLM:
    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self._payloads = list(payloads)
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        payload = self._payloads[self.calls]
        self.calls += 1
        return AIMessage(content=json.dumps(payload, ensure_ascii=False))


def _fake_sql_runner(rows_by_query: dict[str, list[dict[str, Any]]]):
    called_queries: list[str] = []

    async def _runner(sub_query: str, state: OrchestratorState, writer: Any) -> dict[str, Any]:
        called_queries.append(sub_query)
        rows = rows_by_query.get(
            sub_query,
            [
                {"month": "2025-01", "gmv": 1000.0},
                {"month": "2025-02", "gmv": 1500.0},
                {"month": "2025-03", "gmv": 900.0},
            ],
        )
        cols = list(rows[0].keys()) if rows else []
        writer({"type": "sql", "agent": "sql_agent", "sub_query": sub_query, "sql": "SELECT ..."})
        writer(
            {
                "type": "result",
                "agent": "sql_agent",
                "sub_query": sub_query,
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "truncated": False,
            }
        )
        return {
            "sub_query": sub_query,
            "sql": "SELECT ...",
            "explanation": "查询完成",
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
        }

    return _runner, called_queries


async def test_orchestrator_chitchat_skips_sql():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            {
                "intent": "chitchat",
                "rewritten_query": "你好",
                "ambiguity_level": "clear",
                "direct_reply": "你好！我是 MetricPilot 智能问数助手。",
            }
        ]
    )
    runner, called = _fake_sql_runner({})
    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(query="你好", knowledge_base_id="retail_demo"),
            config={"configurable": {"thread_id": "t-chat"}},
            context=ctx,
            stream_mode="custom",
        )
    ]
    assert called == []
    assert any(e.get("type") == "answer" and "MetricPilot" in e["message"] for e in events)


async def test_orchestrator_hitl_clarify_and_resume():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            {
                "intent": "clarify",
                "rewritten_query": "帮我分析一下数据",
                "ambiguity_level": "blocking",
                "clarification_question": "请问您想先了解哪个指标与维度？",
                "clarification_options": ["2025年各月GMV趋势", "各渠道成交额对比"],
            },
            {
                "intent": "data_query",
                "rewritten_query": "2025年各月GMV趋势",
                "ambiguity_level": "clear",
                "sub_queries": ["2025年各月GMV趋势"],
            },
        ]
    )
    runner, called = _fake_sql_runner({})
    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    cfg = {"configurable": {"thread_id": "t-hitl"}}

    first_events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="帮我分析一下数据",
                knowledge_base_id="retail_demo",
                allow_clarification=True,
                clarification_round=0,
                max_clarification_rounds=2,
            ),
            config=cfg,
            context=ctx,
            stream_mode="custom",
        )
    ]
    assert called == []
    assert not any(e.get("type") == "answer" for e in first_events)

    snapshot = await graph.aget_state(cfg)
    assert len(snapshot.interrupts) == 1
    assert snapshot.interrupts[0].value["round"] == 1

    resumed_events = [
        e
        async for e in graph.astream(
            input=Command(resume="2025年各月GMV趋势"),
            config=cfg,
            context=ctx,
            stream_mode="custom",
        )
    ]
    assert called == ["2025年各月GMV趋势"]
    assert any(e.get("type") == "chart" and e.get("chart_type") == "line" for e in resumed_events)
    assert any(e.get("type") == "answer" for e in resumed_events)


async def test_orchestrator_clarification_cap_prevents_infinite_loop():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            {
                "intent": "clarify",
                "rewritten_query": "还是看看销售",
                "ambiguity_level": "blocking",
                "clarification_question": "再确认一次？",
                "clarification_options": ["选项A"],
            },
            {
                "answer_markdown": "已按默认成交总额口径为您汇总完成。",
                "follow_up_suggestions": ["按品类拆解"],
            },
        ]
    )
    runner, called = _fake_sql_runner({})
    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    cfg = {"configurable": {"thread_id": "t-cap"}}

    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="看看销售",
                knowledge_base_id="retail_demo",
                allow_clarification=True,
                clarification_round=2,
                max_clarification_rounds=2,
            ),
            config=cfg,
            context=ctx,
            stream_mode="custom",
        )
    ]
    assert len(called) == 1
    assert any(e.get("type") == "answer" for e in events)


async def test_orchestrator_multi_agent_parallel_sql_mcp_and_viz():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            {
                "intent": "data_analysis",
                "rewritten_query": "为什么2025年3月成交额下滑？",
                "ambiguity_level": "assumable",
                "assumption_note": "默认采用成交总额(GMV)口径对比月度趋势。",
                "sub_queries": ["2025年1到4月月度GMV趋势", "2025年3月各渠道GMV对比"],
                "use_mcp": True,
            },
            {
                "thought": "查外部活动记录",
                "action": "call_tools",
                "tool_calls": [{"name": "get_campaign_notes", "args": {"month": "2025-03"}}],
            },
            {
                "thought": "获取完毕",
                "action": "final",
                "answer": "3月抖音直播间经历主播调整。",
            },
            {
                "answer_markdown": "2025年3月成交总额出现明显回落，外部原因为抖音主播调整。",
                "follow_up_suggestions": ["查看华东区退款明细", "对比4月恢复情况"],
            },
        ]
    )
    runner, called = _fake_sql_runner(
        {
            "2025年1到4月月度GMV趋势": [
                {"month": "2025-01", "gmv": 1000.0},
                {"month": "2025-02", "gmv": 1200.0},
                {"month": "2025-03", "gmv": 700.0},
            ],
            "2025年3月各渠道GMV对比": [
                {"channel_name": "天猫旗舰店", "gmv": 450.0},
                {"channel_name": "抖音直播间", "gmv": 250.0},
            ],
        }
    )
    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="为什么3月销售额下滑？",
                knowledge_base_id="retail_demo",
                mcp_config={
                    "url": "http://localhost:9001/mcp",
                    "enabled_tools": ["get_campaign_notes"],
                },
                enabled_mcp_tools=["get_campaign_notes"],
            ),
            config={"configurable": {"thread_id": "t-multi"}},
            context=ctx,
            stream_mode="custom",
        )
    ]

    assert set(called) == {"2025年1到4月月度GMV趋势", "2025年3月各渠道GMV对比"}
    assert any(e.get("type") == "tool_result" for e in events)
    assert any(e.get("type") == "chart" and e.get("chart_type") == "line" for e in events)
    answers = [e for e in events if e.get("type") == "answer"]
    assert len(answers) == 1
    assert len(answers[0]["follow_up_suggestions"]) == 2


async def test_fast_sql_single_row_renders_values_in_answer():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            {
                "intent": "data_query",
                "rewritten_query": "2025年全部订单的成交总额和订单总数分别是多少？",
                "ambiguity_level": "clear",
                "sub_queries": ["2025年全部订单的成交总额和订单总数分别是多少？"],
            }
        ]
    )
    runner, _ = _fake_sql_runner(
        {
            "2025年全部订单的成交总额和订单总数分别是多少？": [
                {"total_gmv": 1823456.78, "total_orders": 2460}
            ]
        }
    )
    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="2025年全部订单的成交总额和订单总数分别是多少？",
                knowledge_base_id="retail_demo",
            ),
            config={"configurable": {"thread_id": "t-fast-1row"}},
            context=ctx,
            stream_mode="custom",
        )
    ]
    answers = [e for e in events if e.get("type") == "answer"]
    assert len(answers) == 1
    msg = answers[0]["message"]
    assert "**total_gmv**：1,823,456.78" in msg
    assert "**total_orders**：2,460" in msg
