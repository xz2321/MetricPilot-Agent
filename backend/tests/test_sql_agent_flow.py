"""End-to-end async workflow tests for the Fast-Path LangGraph SQL Agent."""

import json
from typing import Any

from langchain_core.messages import AIMessage

from metric_pilot.agents.sql_agent import sql_agent_graph
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
from metric_pilot.retrieval.retriever import (
    JoinEdge,
    RetrievalBundle,
    RetrievedColumn,
    RetrievedMetric,
    RetrievedTable,
)


class ScriptedLLM:
    """Deterministic fake chat model returning pre-scripted JSON payloads."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        payload = self._responses[self.calls]
        self.calls += 1
        return AIMessage(content=json.dumps(payload, ensure_ascii=False))


class FakeRetriever:
    def __init__(self, bundle: RetrievalBundle) -> None:
        self._bundle = bundle

    async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
        return self._bundle


class FakeExecutor:
    def __init__(self, *, fail_explain_times: int = 0, always_fail: bool = False) -> None:
        self.fail_explain_times = fail_explain_times
        self.always_fail = always_fail
        self.explain_calls = 0
        self.execute_calls = 0

    async def explain(self, sql: str) -> None:
        self.explain_calls += 1
        if self.always_fail or self.explain_calls <= self.fail_explain_times:
            raise RuntimeError("column foo does not exist")

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        self.execute_calls += 1
        return {
            "columns": ["region", "gmv"],
            "rows": [{"region": "华东", "gmv": 128000.5}],
            "row_count": 1,
            "truncated": False,
            "row_limit": effective_limit,
        }


def _sample_bundle() -> RetrievalBundle:
    return RetrievalBundle(
        tables=[
            RetrievedTable(
                id="retail_demo.fact_orders",
                name="fact_orders",
                role="fact",
                description="订单事实表",
                row_count=2460,
                time_column="order_date",
                min_date="2025-01-01",
                max_date="2025-12-31",
                columns=[
                    RetrievedColumn(
                        id="fact_orders.gmv",
                        table_id="retail_demo.fact_orders",
                        name="gmv",
                        data_type="numeric(12,2)",
                        role="measure",
                        description="成交总额",
                    )
                ],
            )
        ],
        metrics=[
            RetrievedMetric(
                id="retail_demo.gmv",
                name="成交总额",
                aliases=["GMV"],
                description="成交总额",
                formula_sql="SUM(fact_orders.gmv)",
                dependent_columns=["fact_orders.gmv"],
            )
        ],
        join_edges=[JoinEdge("fact_orders.customer_id", "dim_customers.customer_id")],
        matched_values=[],
    )


async def test_sql_agent_happy_path_two_llm_calls():
    llm = ScriptedLLM(
        [
            {"column_queries": ["成交额"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "ready",
                "sql": "SELECT SUM(gmv) AS total_gmv FROM fact_orders",
                "explanation": "汇总成交总额",
            },
        ]
    )
    executor = FakeExecutor()
    state = SqlAgentState(
        query="总成交额是多少",
        knowledge_base_id="retail_demo",
        knowledge_base_name="全渠道零售经营数据",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=FakeRetriever(_sample_bundle()),
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        chunk
        async for chunk in sql_agent_graph.astream(
            input=state, context=ctx, stream_mode="custom"
        )
    ]

    assert llm.calls == 2
    assert executor.explain_calls == 1
    assert executor.execute_calls == 1
    result_events = [e for e in events if e.get("type") == "result"]
    assert len(result_events) == 1
    assert result_events[0]["rows"] == [{"region": "华东", "gmv": 128000.5}]


async def test_sql_agent_insufficient_context_emits_notice():
    llm = ScriptedLLM(
        [
            {"column_queries": ["物流单号"], "metric_queries": [], "value_terms": []},
            {
                "status": "insufficient",
                "sql": "",
                "missing_reason": "缺少物流承运商与时效字段",
            },
        ]
    )
    executor = FakeExecutor()
    state = SqlAgentState(
        query="各快递公司的平均签收时长是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=FakeRetriever(_sample_bundle()),
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        chunk
        async for chunk in sql_agent_graph.astream(
            input=state, context=ctx, stream_mode="custom"
        )
    ]

    assert executor.explain_calls == 0
    assert executor.execute_calls == 0
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "缺少物流" in notices[0]["message"]


async def test_sql_agent_self_correction_succeeds():
    llm = ScriptedLLM(
        [
            {"column_queries": ["成交额"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "ready",
                "sql": "SELECT foo FROM fact_orders",
                "explanation": "错误字段尝试",
            },
            {
                "sql": "SELECT SUM(gmv) AS total_gmv FROM fact_orders",
                "fix_summary": "替换为真实字段 gmv",
            },
        ]
    )
    executor = FakeExecutor(fail_explain_times=1)
    state = SqlAgentState(
        query="总成交额是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=FakeRetriever(_sample_bundle()),
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        chunk
        async for chunk in sql_agent_graph.astream(
            input=state, context=ctx, stream_mode="custom"
        )
    ]

    assert llm.calls == 3
    assert executor.explain_calls == 2
    assert executor.execute_calls == 1
    assert any(e.get("type") == "result" for e in events)


async def test_sql_agent_exhausts_max_retries():
    llm = ScriptedLLM(
        [
            {"column_queries": ["成交额"], "metric_queries": ["GMV"], "value_terms": []},
            {"status": "ready", "sql": "SELECT bad1 FROM fact_orders", "explanation": "try0"},
            {"sql": "SELECT bad2 FROM fact_orders", "fix_summary": "try1"},
            {"sql": "SELECT bad3 FROM fact_orders", "fix_summary": "try2"},
        ]
    )
    executor = FakeExecutor(always_fail=True)
    state = SqlAgentState(
        query="总成交额是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=FakeRetriever(_sample_bundle()),
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        chunk
        async for chunk in sql_agent_graph.astream(
            input=state, context=ctx, stream_mode="custom"
        )
    ]

    assert llm.calls == 4
    assert executor.explain_calls == 3
    assert executor.execute_calls == 0
    errors = [e for e in events if e.get("type") == "error"]
    assert len(errors) == 1
    assert "2 次" in errors[0]["message"]
