"""Tests for fast/strong dual-model tiering across Settings, SQL Agent, Orchestrator, and Report Agent."""

import json
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from test_mcp_security_and_client import FakeMcpClient
from test_orchestrator_multi_agent import _fake_sql_runner
from test_sql_agent_flow import FakeExecutor, FakeRetriever, _sample_bundle

from metric_pilot.agents.llm import create_chat_model, create_fast_chat_model
from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    build_orchestrator_graph,
)
from metric_pilot.agents.sql_agent import sql_agent_graph
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
from metric_pilot.config.settings import Settings


class _TieredQueueLLM:
    def __init__(self, label: str, payloads: list[dict[str, Any]]) -> None:
        self.label = label
        self._payloads = list(payloads)
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        payload = self._payloads[self.calls]
        self.calls += 1
        return AIMessage(content=json.dumps(payload, ensure_ascii=False))


def test_settings_fast_model_fallback_and_override():
    base_only = Settings(_env_file=None, llm_model="deepseek-v4-pro", llm_fast_model="", llm_api_key="k")
    assert base_only.effective_fast_llm_model == "deepseek-v4-pro"
    assert create_chat_model(base_only).model_name == "deepseek-v4-pro"
    assert create_fast_chat_model(base_only).model_name == "deepseek-v4-pro"

    tiered = Settings(
        _env_file=None,
        llm_model="deepseek-v4-pro",
        llm_fast_model="deepseek-chat",
        llm_fast_timeout_seconds=30,
        llm_api_key="k",
    )
    assert tiered.effective_fast_llm_model == "deepseek-chat"
    fast_client = create_fast_chat_model(tiered)
    assert fast_client.model_name == "deepseek-chat"
    assert fast_client.request_timeout == 30


async def test_sql_agent_uses_fast_llm_for_draft_and_strong_llm_for_repair():
    fast_llm = _TieredQueueLLM(
        "fast",
        [
            {"column_queries": ["GMV"], "metric_queries": ["成交总额"], "value_terms": []},
            {
                "status": "ready",
                "sql": "SELECT SUM(gmv) AS total_gmv FROM dw.unknown_table",
                "explanation": "初稿查询（故意错误表名触发修正）",
            },
        ],
    )
    strong_llm = _TieredQueueLLM(
        "strong",
        [
            {
                "sql": "SELECT SUM(gmv) AS total_gmv FROM dw.fact_orders",
                "fix_summary": "将表名修正为 fact_orders",
            }
        ],
    )

    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=FakeRetriever(_sample_bundle()),
        query_executor=FakeExecutor(),
        max_retries=2,
        max_rows=1000,
    )
    state = SqlAgentState(
        query="总GMV是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_products"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]
    assert fast_llm.calls == 2
    assert strong_llm.calls == 1

    steps = [e for e in events if e.get("type") == "step" and e.get("status") == "done"]
    tiers_by_step = {s["step"]: s.get("model_tier") for s in steps}
    assert tiers_by_step["规划检索"] == "fast"
    assert tiers_by_step["生成 SQL"] == "fast"
    assert tiers_by_step["修正 SQL"] == "strong"
    assert any(e.get("type") == "result" for e in events)


async def test_orchestrator_and_report_use_fast_for_planning_strong_for_synthesis():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    fast_llm = _TieredQueueLLM(
        "fast",
        [
            {
                "intent": "report_generation",
                "rewritten_query": "2025年经营报表",
                "ambiguity_level": "clear",
            },
            {
                "title": "2025经营报表",
                "subtitle": "概览",
                "scope_note": "2025全年",
                "sections": [
                    {
                        "id": "kpi_1",
                        "title": "核心指标",
                        "kind": "kpi",
                        "span": "full",
                        "sub_query": "核心GMV汇总",
                    }
                ],
            },
        ],
    )
    strong_llm = _TieredQueueLLM(
        "strong",
        [
            {
                "executive_summary": "整体稳步增长。",
                "key_findings": ["GMV 达到预期"],
                "recommendations": ["继续保持"],
                "follow_up_suggestions": ["查看渠道明细"],
            }
        ],
    )
    runner, _ = _fake_sql_runner({})
    ctx = OrchestratorContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        sql_runner=runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )

    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="生成2025年经营报表",
                knowledge_base_id="retail_demo",
                report_mode=True,
            ),
            config={"configurable": {"thread_id": "t-tier-report"}},
            context=ctx,
            stream_mode="custom",
        )
    ]
    assert fast_llm.calls == 2
    assert strong_llm.calls == 1

    agent_steps = [e for e in events if e.get("type") == "agent_step" and e.get("status") == "done"]
    tiers = {s["agent"]: s.get("model_tier") for s in agent_steps}
    assert tiers["supervisor"] == "fast"
    assert tiers["report_planner"] == "fast"
    assert tiers["report_synthesizer"] == "strong"
