"""Tests for built-in time tools, prompt time injection, and tool_only routing."""

import json
from datetime import date

from langgraph.checkpoint.memory import MemorySaver
from test_mcp_security_and_client import FakeMcpClient
from test_orchestrator_multi_agent import QueueLLM, _fake_sql_runner

from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    build_orchestrator_graph,
)
from metric_pilot.agents.orchestrator_prompts import build_supervisor_human
from metric_pilot.agents.prompts import build_generate_sql_human, build_plan_retrieval_human
from metric_pilot.tools.time_tools import (
    _resolve_timezone,
    execute_builtin_tool,
    format_current_time_context,
    get_current_time,
    resolve_relative_date_range,
)


def test_get_current_time_and_timezone_fallback():
    info = get_current_time("Asia/Shanghai")
    assert len(info["date"]) == 10
    assert len(info["time"]) == 8
    assert info["weekday"].startswith("星期")
    assert info["timezone"] == "Asia/Shanghai"

    formatted = format_current_time_context(info)
    assert info["date"] in formatted
    assert info["weekday"] in formatted

    _, utc_label = _resolve_timezone("UTC")
    assert utc_label == "UTC"


def test_resolve_relative_date_range_expressions():
    ref = date(2026, 12, 8)  # Tuesday

    assert resolve_relative_date_range("今天", reference_date=ref)["start_date"] == "2026-12-08"
    assert resolve_relative_date_range("昨天", reference_date=ref)["start_date"] == "2026-12-07"

    this_week = resolve_relative_date_range("本周", reference_date=ref)
    assert (this_week["start_date"], this_week["end_date"]) == ("2026-12-07", "2026-12-08")

    last_week = resolve_relative_date_range("上周", reference_date=ref)
    assert (last_week["start_date"], last_week["end_date"]) == ("2026-11-30", "2026-12-06")

    this_month = resolve_relative_date_range("本月", reference_date=ref)
    assert (this_month["start_date"], this_month["end_date"]) == ("2026-12-01", "2026-12-08")

    last_month = resolve_relative_date_range("上个月", reference_date=ref)
    assert (last_month["start_date"], last_month["end_date"]) == ("2026-11-01", "2026-11-30")

    last_7 = resolve_relative_date_range("近7天", reference_date=ref)
    assert (last_7["start_date"], last_7["end_date"], last_7["days"]) == ("2026-12-02", "2026-12-08", 7)

    last_30 = resolve_relative_date_range("近30天", reference_date=ref)
    assert (last_30["start_date"], last_30["end_date"], last_30["days"]) == ("2026-11-09", "2026-12-08", 30)

    last_year = resolve_relative_date_range("去年", reference_date=ref)
    assert (last_year["start_date"], last_year["end_date"]) == ("2025-01-01", "2025-12-31")

    try:
        resolve_relative_date_range("未知时间", reference_date=ref)
    except ValueError as exc:
        assert "暂不支持" in str(exc)
    else:
        raise AssertionError("Expected ValueError for unsupported expression")


def test_execute_builtin_tool_success_and_unknown():
    out_ok, is_err = execute_builtin_tool("get_current_time", {"timezone_name": "Asia/Shanghai"})
    assert not is_err
    data = json.loads(out_ok)
    assert "date" in data and "time" in data

    out_range, is_err_range = execute_builtin_tool(
        "resolve_relative_date_range",
        {"expression": "上个月", "reference_date": "2026-12-08"},
    )
    assert not is_err_range
    assert json.loads(out_range)["start_date"] == "2026-11-01"

    out_bad, is_err_bad = execute_builtin_tool("missing_tool", {})
    assert is_err_bad
    assert "未知内置工具" in json.loads(out_bad)["error"]


def test_prompt_builders_inject_current_time():
    sup_msg = build_supervisor_human(
        query="上个月成交额是多少？",
        kb_name="retail_demo",
        catalog_summary="{}",
        history=[],
        enabled_mcp_tools=[],
        allow_clarification=True,
        clarification_round=0,
    )
    assert "当前系统时间：" in sup_msg

    plan_msg = build_plan_retrieval_human("上个月成交额是多少？", "retail_demo")
    assert "当前系统时间：" in plan_msg

    sql_msg = build_generate_sql_human(
        query="上个月成交额是多少？",
        kb_name="retail_demo",
        dialect="postgres",
        retrieval_context="### 表",
    )
    assert "当前系统时间：" in sql_msg


async def test_orchestrator_tool_only_executes_builtin_time_tool():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = QueueLLM(
        [
            {
                "intent": "tool_only",
                "rewritten_query": "现在几点了？上个月对应哪几天？",
                "ambiguity_level": "clear",
                "builtin_tool_calls": [
                    {"name": "get_current_time", "args": {}},
                    {"name": "resolve_relative_date_range", "args": {"expression": "上个月"}},
                ],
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
            input=OrchestratorState(query="现在几点了？", knowledge_base_id="retail_demo"),
            config={"configurable": {"thread_id": "t-builtin-tool"}},
            context=ctx,
            stream_mode="custom",
        )
    ]
    assert called == []
    tool_calls = [e for e in events if e.get("type") == "tool_call"]
    tool_results = [e for e in events if e.get("type") == "tool_result"]
    answers = [e for e in events if e.get("type") == "answer"]
    assert [t["name"] for t in tool_calls] == ["get_current_time", "resolve_relative_date_range"]
    assert len(tool_results) == 2
    assert len(answers) == 1
    assert "当前时间" in answers[0]["message"]
    assert "上个月" in answers[0]["message"]
