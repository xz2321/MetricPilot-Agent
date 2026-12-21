"""Tests for CRAG expanded retrieval, FK target parsing, and zero-row execution probes."""

import json
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from test_api_smoke import TEST_ADMIN, FakeDbManager, FakeMetadataRepo, _collect_sse
from test_mcp_security_and_client import FakeMcpClient
from test_sql_agent_flow import FakeExecutor, _sample_bundle

from metric_pilot.agents.orchestrator import (
    OrchestratorContext,
    OrchestratorState,
    build_orchestrator_graph,
)
from metric_pilot.agents.prompts import SqlGenerationOutput
from metric_pilot.agents.sql_agent import sql_agent_graph
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
from metric_pilot.analytics.charts import build_chart_spec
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
from metric_pilot.retrieval.retriever import (
    JoinEdge,
    MatchedEnumValue,
    RetrievalBundle,
    RetrievedColumn,
    RetrievedTable,
    _parse_fk_target_table,
)
from metric_pilot.security.sql_guard import build_safe_probe_sql


class _QueueLLM:
    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self._payloads = list(payloads)
        self.calls = 0
        self.prompts: list[Any] = []

    async def ainvoke(self, messages: Any) -> AIMessage:
        self.prompts.append(messages)
        payload = self._payloads[self.calls]
        self.calls += 1
        return AIMessage(content=json.dumps(payload, ensure_ascii=False))


def _expanded_bundle_with_channels() -> RetrievalBundle:
    base = _sample_bundle()
    channel_table = RetrievedTable(
        id="retail_demo.dim_channels",
        name="dim_channels",
        role="dimension",
        description="销售渠道维度表",
        row_count=6,
        time_column=None,
        min_date=None,
        max_date=None,
        columns=[
            RetrievedColumn(
                id="retail_demo.dim_channels.channel_id",
                table_id="retail_demo.dim_channels",
                name="channel_id",
                data_type="varchar(16)",
                role="pk",
                description="渠道ID",
            ),
            RetrievedColumn(
                id="retail_demo.dim_channels.channel_name",
                table_id="retail_demo.dim_channels",
                name="channel_name",
                data_type="varchar(64)",
                role="dimension",
                description="渠道名称",
                examples=["天猫旗舰店", "抖音直播间"],
            ),
        ],
    )
    return RetrievalBundle(
        tables=[*base.tables, channel_table],
        metrics=base.metrics,
        join_edges=[
            *base.join_edges,
            JoinEdge("fact_orders.channel_id", "dim_channels.channel_id"),
        ],
        matched_values=[
            MatchedEnumValue(
                column_id="retail_demo.dim_channels.channel_name",
                table_name="dim_channels",
                column_name="channel_name",
                value_text="抖音直播间",
            )
        ],
    )


class _ExpandableRetriever:
    def __init__(self, initial: RetrievalBundle, expanded: RetrievalBundle) -> None:
        self._initial = initial
        self._expanded = expanded
        self.retrieve_calls = 0
        self.expand_calls = 0
        self.last_missing_concepts: list[str] = []

    async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
        self.retrieve_calls += 1
        return self._initial

    async def retrieve_expanded(
        self,
        *,
        kb_id: str,
        query: str,
        column_queries: list[str],
        metric_queries: list[str],
        value_terms: list[str],
        missing_concepts: list[str],
    ) -> RetrievalBundle:
        del kb_id, query, column_queries, metric_queries, value_terms
        self.expand_calls += 1
        self.last_missing_concepts = list(missing_concepts)
        return self._expanded


class _ZeroRowProbeExecutor:
    def __init__(self, *, rows_sequence: list[list[dict[str, Any]]]) -> None:
        self._rows_sequence = list(rows_sequence)
        self.explain_calls = 0
        self.execute_calls = 0
        self.executed_sqls: list[str] = []

    async def explain(self, sql: str) -> None:
        self.explain_calls += 1

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        del check_truncation
        idx = min(self.execute_calls, len(self._rows_sequence) - 1)
        rows = self._rows_sequence[idx]
        self.execute_calls += 1
        self.executed_sqls.append(sql)
        cols = list(rows[0].keys()) if rows else ["total_gmv"]
        return {
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "truncated": False,
            "row_limit": effective_limit,
        }


async def test_crag_expand_retrieve_rescues_first_round_miss():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["成交额"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "insufficient",
                "sql": "",
                "missing_reason": "缺少销售渠道维度表",
                "missing_concepts": ["渠道", "dim_channels"],
                "suggested_alternatives": [],
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "status": "ready",
                "sql": (
                    "SELECT c.channel_name, SUM(o.gmv) AS gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "GROUP BY c.channel_name"
                ),
                "explanation": "按销售渠道统计成交总额",
            }
        ]
    )
    retriever = _ExpandableRetriever(_sample_bundle(), _expanded_bundle_with_channels())
    executor = FakeExecutor()

    state = SqlAgentState(
        query="各渠道的成交总额是多少",
        knowledge_base_id="retail_demo",
        knowledge_base_name="全渠道零售经营数据",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_channels"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=retriever,  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert fast_llm.calls == 2
    assert strong_llm.calls == 1
    assert retriever.expand_calls == 1
    assert retriever.last_missing_concepts == ["渠道", "dim_channels"]
    assert executor.execute_calls == 1
    assert any(e.get("type") == "result" for e in events)
    assert not any(e.get("type") == "notice" for e in events)
    done_steps = [e for e in events if e.get("type") == "step" and e.get("status") == "done"]
    assert any(s.get("step") == "补充扩召回元数据" for s in done_steps)
    assert any(
        s.get("step") == "补充后生成 SQL" and s.get("model_tier") == "strong"
        for s in done_steps
    )


async def test_crag_short_circuits_when_expanded_context_unchanged():
    same_bundle = _sample_bundle()
    llm = _QueueLLM(
        [
            {"column_queries": ["物流"], "metric_queries": [], "value_terms": []},
            {
                "status": "insufficient",
                "sql": "",
                "missing_reason": "当前知识库缺少物流承运商与签收时效字段",
                "missing_concepts": ["物流", "快递"],
                "suggested_alternatives": ["查看各渠道成交总额与退款率", "分析各商品品类毛利率"],
            },
        ]
    )
    retriever = _ExpandableRetriever(same_bundle, same_bundle)
    executor = FakeExecutor()

    state = SqlAgentState(
        query="各快递公司平均签收时长是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=retriever,  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert llm.calls == 2  # Short-circuited without a 3rd LLM call
    assert retriever.expand_calls == 1
    assert executor.execute_calls == 0
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "缺少物流承运商" in notices[0]["message"]
    assert "2025-01-01 ~ 2025-12-31" in notices[0]["message"]
    assert notices[0]["suggested_alternatives"] == [
        "查看各渠道成交总额与退款率",
        "分析各商品品类毛利率",
    ]


async def test_crag_stops_after_one_expansion_round():
    llm = _QueueLLM(
        [
            {"column_queries": ["利润"], "metric_queries": ["净利润"], "value_terms": []},
            {
                "status": "insufficient",
                "sql": "",
                "missing_reason": "首轮缺少费用字段",
                "missing_concepts": ["运营费用"],
            },
            {
                "status": "insufficient",
                "sql": "",
                "missing_reason": "当前知识库仅含毛利额，缺少税费与运营费用明细，无法计算净利润",
                "missing_concepts": ["税费"],
                "suggested_alternatives": ["按月查看毛利额与毛利率趋势"],
            },
        ]
    )
    retriever = _ExpandableRetriever(_sample_bundle(), _expanded_bundle_with_channels())
    executor = FakeExecutor()

    state = SqlAgentState(
        query="2025年各渠道净利润是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_channels"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=retriever,  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert llm.calls == 3
    assert retriever.expand_calls == 1
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "净利润" in notices[0]["message"]
    assert notices[0]["suggested_alternatives"] == ["按月查看毛利额与毛利率趋势"]


async def test_zero_row_probe_heals_enum_mismatch():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["渠道", "GMV"], "metric_queries": ["GMV"], "value_terms": ["抖音"]},
            {
                "status": "ready",
                "sql": (
                    "SELECT SUM(o.gmv) AS total_gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "WHERE c.channel_name = '抖音'"
                ),
                "explanation": "查询抖音渠道成交总额",
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "sql": (
                    "SELECT SUM(o.gmv) AS total_gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "WHERE c.channel_name = '抖音直播间'"
                ),
                "fix_summary": "将渠道过滤值修正为数据库真实枚举 '抖音直播间'",
            }
        ]
    )

    class _EnumProbeRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            if kwargs.get("value_terms") == ["抖音"] and not kwargs.get("column_queries"):
                return RetrievalBundle(
                    tables=[],
                    metrics=[],
                    join_edges=[],
                    matched_values=[
                        MatchedEnumValue(
                            column_id="retail_demo.dim_channels.channel_name",
                            table_name="dim_channels",
                            column_name="channel_name",
                            value_text="抖音直播间",
                        )
                    ],
                )
            return _expanded_bundle_with_channels()

    executor = _ZeroRowProbeExecutor(rows_sequence=[[], [{"total_gmv": 325000.0}]])

    state = SqlAgentState(
        query="抖音的成交总额是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_channels"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_EnumProbeRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 2
    assert strong_llm.calls == 1
    assert "抖音直播间" in str(strong_llm.prompts[0][-1].content)
    assert any(e.get("step") == "排查空结果枚举值" for e in events)
    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == 1
    assert results[0]["rows"] == [{"total_gmv": 325000.0}]


async def test_zero_row_probe_detects_date_out_of_bounds_without_rewriting_year():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["成交额", "下单日期"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "ready",
                "sql": "SELECT SUM(gmv) AS total_gmv FROM fact_orders WHERE order_date >= '2026-01-01'",
                "explanation": "查询2026年成交总额",
            },
        ]
    )
    strong_llm = _QueueLLM([])

    class _PlainRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            return _sample_bundle()

    executor = _ZeroRowProbeExecutor(rows_sequence=[[]])
    state = SqlAgentState(
        query="2026年成交总额是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_PlainRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 1
    assert strong_llm.calls == 0
    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == 1
    assert results[0]["row_count"] == 0
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "2026-01-01" in notices[0]["message"]
    assert "2025-01-01 ~ 2025-12-31" in notices[0]["message"]


def test_fk_target_table_parser_and_sql_generation_output_coercion():
    assert _parse_fk_target_table("dim_channels.channel_id", "retail_demo") == "dim_channels"
    assert (
        _parse_fk_target_table("retail_demo.dim_channels.channel_id", "retail_demo")
        == "dim_channels"
    )
    assert _parse_fk_target_table(None, "retail_demo") is None
    assert _parse_fk_target_table("invalid_no_dot", "retail_demo") is None

    parsed = SqlGenerationOutput.model_validate(
        {
            "status": "insufficient",
            "missing_reason": "缺少指标",
            "missing_concepts": None,
            "suggested_alternatives": None,
        }
    )
    assert parsed.missing_concepts == []
    assert parsed.suggested_alternatives == []


async def test_partial_answer_executes_solvable_sql_and_emits_partial_notice():
    same_bundle = _sample_bundle()
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["成交额", "物流时效"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "partial",
                "sql": "SELECT SUM(gmv) AS total_gmv FROM fact_orders",
                "explanation": "已统计2025年成交总额",
                "missing_reason": "当前知识库缺少物流签收时长字段，仅返回成交总额部分。",
                "missing_concepts": ["物流签收时长"],
                "suggested_alternatives": ["查看各渠道退款率与净销售额"],
            },
        ]
    )
    strong_llm = _QueueLLM([])
    retriever = _ExpandableRetriever(same_bundle, same_bundle)
    executor = FakeExecutor()

    state = SqlAgentState(
        query="2025年成交总额和平均快递签收时长分别是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=retriever,  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert fast_llm.calls == 2
    assert strong_llm.calls == 0  # Expanded context unchanged -> reuses partial SQL directly
    assert retriever.expand_calls == 1
    assert executor.execute_calls == 1
    results = [e for e in events if e.get("type") == "result"]
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(results) == 1
    assert len(notices) == 1
    assert "缺少物流签收时长" in notices[0]["message"]
    assert notices[0]["can_upload_data"] is True
    assert notices[0]["suggested_alternatives"] == ["查看各渠道退款率与净销售额"]


async def test_partial_answer_upgrades_to_full_ready_after_crag_expansion():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["成交额"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "partial",
                "sql": "SELECT SUM(gmv) AS total_gmv FROM fact_orders",
                "explanation": "仅统计整体GMV",
                "missing_reason": "缺少渠道维度表",
                "missing_concepts": ["渠道", "dim_channels"],
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "status": "ready",
                "sql": (
                    "SELECT c.channel_name, SUM(o.gmv) AS gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "GROUP BY c.channel_name"
                ),
                "explanation": "按销售渠道统计成交总额",
            }
        ]
    )
    retriever = _ExpandableRetriever(_sample_bundle(), _expanded_bundle_with_channels())
    executor = FakeExecutor()

    state = SqlAgentState(
        query="各渠道成交总额是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_channels"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=retriever,  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert fast_llm.calls == 2
    assert strong_llm.calls == 1
    assert executor.execute_calls == 1
    assert len([e for e in events if e.get("type") == "sql"]) == 1
    assert not any(e.get("type") == "notice" for e in events)


async def test_emit_insufficient_includes_cross_kb_suggestions():
    same_bundle = _sample_bundle()

    class _CrossKbRetriever(_ExpandableRetriever):
        async def find_alternative_kbs(
            self,
            *,
            exclude_kb_id: str,
            query: str,
            missing_concepts: list[str],
            limit: int = 3,
        ) -> list[dict[str, Any]]:
            del exclude_kb_id, query, missing_concepts, limit
            return [
                {
                    "kb_id": "logistics_kb",
                    "kb_name": "物流履约明细库",
                    "description": "快递与签收时效",
                    "matched_tables": ["fact_shipments"],
                    "matched_items": ["fact_shipments.delivery_hours"],
                }
            ]

    llm = _QueueLLM(
        [
            {"column_queries": ["物流"], "metric_queries": [], "value_terms": []},
            {
                "status": "insufficient",
                "sql": "",
                "missing_reason": "当前知识库缺少物流签收字段",
                "missing_concepts": ["签收时长", "物流"],
                "suggested_alternatives": ["查看各渠道成交总额"],
            },
        ]
    )
    retriever = _CrossKbRetriever(same_bundle, same_bundle)
    executor = FakeExecutor()

    state = SqlAgentState(
        query="各快递平均签收时长是多少",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=llm,  # type: ignore[typeddict-item]
        retriever=retriever,  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "物流履约明细库" in notices[0]["message"]
    assert notices[0]["suggested_kbs"][0]["kb_id"] == "logistics_kb"
    assert notices[0]["can_upload_data"] is True
    assert notices[0]["original_query"] == "各快递平均签收时长是多少"


async def test_fast_sql_node_renders_answer_and_chart_for_partial_result():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    llm = _QueueLLM(
        [
            {
                "intent": "data_query",
                "rewritten_query": "2025年各渠道GMV及快递签收时长",
                "ambiguity_level": "clear",
                "sub_queries": ["2025年各渠道GMV及快递签收时长"],
            }
        ]
    )

    async def _partial_runner(
        sub_query: str, state: OrchestratorState, writer: Any
    ) -> dict[str, Any]:
        del state
        rows = [
            {"channel_name": "天猫旗舰店", "gmv": 500000.0},
            {"channel_name": "抖音直播间", "gmv": 320000.0},
        ]
        cols = ["channel_name", "gmv"]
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
        writer(
            {
                "type": "notice",
                "agent": "sql_agent",
                "sub_query": sub_query,
                "message": "当前知识库缺少物流签收时长字段，仅返回各渠道GMV。",
                "suggested_alternatives": ["对比各渠道毛利率"],
                "can_upload_data": True,
                "original_query": sub_query,
            }
        )
        return {
            "sub_query": sub_query,
            "sql": "SELECT ...",
            "explanation": "已先查询各渠道GMV",
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "notice": "当前知识库缺少物流签收时长字段，仅返回各渠道GMV。",
            "suggested_alternatives": ["对比各渠道毛利率"],
            "can_upload_data": True,
        }

    ctx = OrchestratorContext(
        llm=llm,  # type: ignore[typeddict-item]
        sql_runner=_partial_runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="2025年各渠道GMV及快递签收时长",
                knowledge_base_id="retail_demo",
            ),
            config={"configurable": {"thread_id": "t-partial-fast"}},
            context=ctx,
            stream_mode="custom",
        )
    ]

    assert any(e.get("type") == "chart" and e.get("chart_type") == "bar" for e in events)
    assert any(e.get("type") == "notice" for e in events)
    answers = [e for e in events if e.get("type") == "answer"]
    assert len(answers) == 1
    assert answers[0]["follow_up_suggestions"] == ["对比各渠道毛利率"]


def test_api_chat_persists_notice_meta_for_cross_kb_and_upload():
    test_app = create_app()
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    repo = FakeMetadataRepo()
    llm = _QueueLLM(
        [
            {
                "intent": "data_query",
                "rewritten_query": "各快递平均签收时长",
                "ambiguity_level": "clear",
                "sub_queries": ["各快递平均签收时长"],
            }
        ]
    )

    async def _notice_runner(
        sub_query: str, state: OrchestratorState, writer: Any
    ) -> dict[str, Any]:
        del state
        writer(
            {
                "type": "notice",
                "agent": "sql_agent",
                "sub_query": sub_query,
                "message": "当前知识库缺少物流字段",
                "suggested_alternatives": ["查看各渠道成交总额"],
                "suggested_kbs": [
                    {
                        "kb_id": "logistics_kb",
                        "kb_name": "物流履约库",
                        "matched_tables": ["fact_shipments"],
                    }
                ],
                "can_upload_data": True,
                "original_query": sub_query,
            }
        )
        return {
            "sub_query": sub_query,
            "rows": [],
            "notice": "当前知识库缺少物流字段",
            "suggested_alternatives": ["查看各渠道成交总额"],
        }

    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: repo
    test_app.dependency_overrides[get_orchestrator_graph] = lambda: graph
    test_app.dependency_overrides[get_sql_runner] = lambda: _notice_runner
    test_app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()
    test_app.dependency_overrides[get_llm] = lambda: llm

    try:
        with TestClient(test_app) as client:
            frames = _collect_sse(
                client,
                {
                    "query": "各快递平均签收时长",
                    "knowledge_base_id": "retail_demo",
                    "session_id": "sess_notice_meta",
                },
            )
            notices = [f for f in frames if f.get("type") == "notice"]
            assert len(notices) == 1
            assert notices[0]["suggested_kbs"][0]["kb_id"] == "logistics_kb"
            assert notices[0]["can_upload_data"] is True

            assistant_msgs = [m for m in repo.appended_messages if m["role"] == "assistant"]
            assert assistant_msgs
            payload = assistant_msgs[-1]["payload"]
            assert payload["follow_up_suggestions"] == ["查看各渠道成交总额"]
            assert payload["notice_meta"]["can_upload_data"] is True
            assert payload["notice_meta"]["original_query"] == "各快递平均签收时长"
            assert payload["notice_meta"]["suggested_kbs"][0]["kb_id"] == "logistics_kb"
    finally:
        test_app.dependency_overrides.clear()


async def test_mcp_fallback_auto_triggers_when_gate_passes():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    fast_llm = _QueueLLM(
        [
            {
                "intent": "data_query",
                "rewritten_query": "2025年3月抖音主播调整详情",
                "ambiguity_level": "clear",
                "sub_queries": ["2025年3月抖音主播调整详情"],
            },
            {
                "can_answer": True,
                "reason": "get_campaign_notes 可查询3月外部运营活动与主播调整记录",
            },
            {
                "thought": "调用 get_campaign_notes 查询",
                "action": "call_tools",
                "tool_calls": [{"name": "get_campaign_notes", "args": {"month": "2025-03"}}],
            },
            {
                "thought": "已取得外部记录",
                "action": "final",
                "answer": "2025年3月抖音直播间进行主播梯队切换。",
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "answer_markdown": "2025年3月抖音直播间进行了主播梯队切换，影响当月直播转化。",
                "follow_up_suggestions": ["查看2025年3月各渠道GMV对比"],
            }
        ]
    )

    async def _missing_sql_runner(
        sub_query: str, state: OrchestratorState, writer: Any
    ) -> dict[str, Any]:
        del state
        writer(
            {
                "type": "notice",
                "agent": "sql_agent",
                "sub_query": sub_query,
                "message": "当前数仓缺少主播排班与外部运营日志字段",
                "missing_concepts": ["主播调整", "运营日志"],
            }
        )
        return {
            "sub_query": sub_query,
            "rows": [],
            "notice": "当前数仓缺少主播排班与外部运营日志字段",
            "missing_concepts": ["主播调整", "运营日志"],
        }

    mcp_client = FakeMcpClient()
    ctx = OrchestratorContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        sql_runner=_missing_sql_runner,
        mcp_client=mcp_client,  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="3月抖音主播调整详情是什么",
                knowledge_base_id="retail_demo",
                mcp_config={
                    "url": "http://localhost:9001/mcp",
                    "enabled_tools": ["get_campaign_notes"],
                },
                enabled_mcp_tools=["get_campaign_notes"],
            ),
            config={"configurable": {"thread_id": "t-mcp-fb-ok"}},
            context=ctx,
            stream_mode="custom",
        )
    ]

    assert fast_llm.calls == 4
    assert strong_llm.calls == 1
    assert any(e.get("type") == "tool_result" for e in events)
    answers = [e for e in events if e.get("type") == "answer"]
    assert len(answers) == 1
    assert "当前数仓缺少相关字段" in answers[0]["message"]
    assert "主播梯队切换" in answers[0]["message"]


async def test_mcp_fallback_stops_when_gate_rejects():
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    fast_llm = _QueueLLM(
        [
            {
                "intent": "data_query",
                "rewritten_query": "各快递平均签收时长",
                "ambiguity_level": "clear",
                "sub_queries": ["各快递平均签收时长"],
            },
            {
                "can_answer": False,
                "reason": "已启用工具仅支持营销活动备注，无法查询物流签收时长",
            },
        ]
    )
    strong_llm = _QueueLLM([])

    async def _missing_sql_runner(
        sub_query: str, state: OrchestratorState, writer: Any
    ) -> dict[str, Any]:
        del state
        writer(
            {
                "type": "notice",
                "agent": "sql_agent",
                "sub_query": sub_query,
                "message": "当前数仓缺少物流签收字段",
                "missing_concepts": ["物流签收时长"],
                "suggested_alternatives": ["查看各渠道退款率"],
            }
        )
        return {
            "sub_query": sub_query,
            "rows": [],
            "notice": "当前数仓缺少物流签收字段",
            "missing_concepts": ["物流签收时长"],
            "suggested_alternatives": ["查看各渠道退款率"],
        }

    ctx = OrchestratorContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        sql_runner=_missing_sql_runner,
        mcp_client=FakeMcpClient(),  # type: ignore[typeddict-item]
        max_clarification_rounds=2,
    )
    events = [
        e
        async for e in graph.astream(
            input=OrchestratorState(
                query="各快递平均签收时长",
                knowledge_base_id="retail_demo",
                mcp_config={
                    "url": "http://localhost:9001/mcp",
                    "enabled_tools": ["get_campaign_notes"],
                },
                enabled_mcp_tools=["get_campaign_notes"],
            ),
            config={"configurable": {"thread_id": "t-mcp-fb-reject"}},
            context=ctx,
            stream_mode="custom",
        )
    ]

    assert fast_llm.calls == 2
    assert strong_llm.calls == 0
    assert not any(e.get("type") == "tool_call" for e in events)
    assert not any(e.get("type") == "answer" for e in events)
    assert len([e for e in events if e.get("type") == "notice"]) == 1


def test_build_safe_probe_sql_small_and_large_tables_dual_dialect():
    pg_small = build_safe_probe_sql(
        "dim_products", "product_name", dialect="postgres", row_count=24, pattern_count=2
    )
    assert 'FROM "dim_products"' in pg_small
    assert "_probe_src" not in pg_small
    assert 'CAST("product_name" AS TEXT) ILIKE :p0' in pg_small
    assert 'CAST("product_name" AS TEXT) ILIKE :p1' in pg_small

    pg_large = build_safe_probe_sql(
        "big_customers", "customer_name", dialect="postgres", row_count=200_000, pattern_count=1
    )
    assert 'FROM (SELECT "customer_name" FROM "big_customers" WHERE "customer_name" IS NOT NULL LIMIT 10000) AS _probe_src' in pg_large

    mysql_large = build_safe_probe_sql(
        "big_customers", "customer_name", dialect="mysql", row_count=80_000, pattern_count=1
    )
    assert "FROM (SELECT `customer_name` FROM `big_customers` WHERE `customer_name` IS NOT NULL LIMIT 10000) AS _probe_src" in mysql_large
    assert "CAST(`customer_name` AS CHAR) LIKE :p0" in mysql_large


async def test_zero_row_live_text_probe_heals_unindexed_column_and_skips_pk():
    bundle = RetrievalBundle(
        tables=[
            RetrievedTable(
                id="retail_demo.dim_products",
                name="dim_products",
                role="dimension",
                description="商品SKU维度表",
                row_count=120_000,
                time_column=None,
                min_date=None,
                max_date=None,
                columns=[
                    RetrievedColumn(
                        id="retail_demo.dim_products.sku_id",
                        table_id="retail_demo.dim_products",
                        name="sku_id",
                        data_type="varchar(32)",
                        role="pk",
                        description="SKU编码",
                    ),
                    RetrievedColumn(
                        id="retail_demo.dim_products.product_name",
                        table_id="retail_demo.dim_products",
                        name="product_name",
                        data_type="varchar(128)",
                        role="dimension",
                        description="商品名称",
                    ),
                ],
            )
        ],
        metrics=[],
        join_edges=[],
        matched_values=[],
    )

    class _LiveProbeRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            if not kwargs.get("column_queries"):
                return RetrievalBundle(tables=[], metrics=[], join_edges=[], matched_values=[])
            return bundle

    class _LiveProbeExecutor(_ZeroRowProbeExecutor):
        def __init__(self) -> None:
            super().__init__(rows_sequence=[[], [{"list_price": 699.0}]])
            self.probe_calls: list[tuple[str, str, list[str], int, int]] = []

        async def probe_similar_values(
            self,
            table_name: str,
            column_name: str,
            patterns: list[str],
            *,
            row_count: int = 0,
            limit: int = 8,
            probe_timeout_ms: int = 1500,
        ) -> list[str]:
            del limit
            self.probe_calls.append(
                (table_name, column_name, patterns, row_count, probe_timeout_ms)
            )
            if column_name == "product_name":
                return ["声境 AirPro 降噪耳机"]
            return []

    fast_llm = _QueueLLM(
        [
            {"column_queries": ["商品名称", "价格"], "metric_queries": [], "value_terms": ["AirPro耳机"]},
            {
                "status": "ready",
                "sql": "SELECT list_price FROM dim_products WHERE sku_id = 'SKU999' AND product_name = 'AirPro耳机'",
                "explanation": "查询AirPro耳机零售价",
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "sql": "SELECT list_price FROM dim_products WHERE product_name = '声境 AirPro 降噪耳机'",
                "fix_summary": "将商品名修正为真实值 '声境 AirPro 降噪耳机'",
            }
        ]
    )
    executor = _LiveProbeExecutor()
    state = SqlAgentState(
        query="AirPro耳机多少钱",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["dim_products"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_LiveProbeRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 2
    assert len(executor.probe_calls) == 1  # sku_id (pk) was skipped, only product_name probed
    tbl, col, pats, rc, timeout_ms = executor.probe_calls[0]
    assert (tbl, col, rc, timeout_ms) == ("dim_products", "product_name", 120_000, 1500)
    assert "%AirPro%" in pats
    assert strong_llm.calls == 1
    assert any(e.get("step") == "采样排查高基数文本列" for e in events)
    results = [e for e in events if e.get("type") == "result"]
    assert results[-1]["rows"] == [{"list_price": 699.0}]


async def test_zero_row_live_text_probe_degrades_gracefully_on_timeout():
    bundle = RetrievalBundle(
        tables=[
            RetrievedTable(
                id="retail_demo.dim_products",
                name="dim_products",
                role="dimension",
                description="商品SKU维度表",
                row_count=200_000,
                time_column=None,
                min_date=None,
                max_date=None,
                columns=[
                    RetrievedColumn(
                        id="retail_demo.dim_products.product_name",
                        table_id="retail_demo.dim_products",
                        name="product_name",
                        data_type="text",
                        role="dimension",
                        description="商品名称",
                    ),
                ],
            )
        ],
        metrics=[],
        join_edges=[],
        matched_values=[],
    )

    class _PlainRet:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            if not kwargs.get("column_queries"):
                return RetrievalBundle(tables=[], metrics=[], join_edges=[], matched_values=[])
            return bundle

    class _TimeoutProbeExecutor(_ZeroRowProbeExecutor):
        async def probe_similar_values(self, *args: Any, **kwargs: Any) -> list[str]:
            raise TimeoutError("canceling statement due to statement timeout")

    fast_llm = _QueueLLM(
        [
            {"column_queries": ["商品名称"], "metric_queries": [], "value_terms": ["不存在的商品"]},
            {
                "status": "ready",
                "sql": "SELECT list_price FROM dim_products WHERE product_name = '不存在的商品'",
                "explanation": "查询商品价格",
            },
        ]
    )
    strong_llm = _QueueLLM([])
    executor = _TimeoutProbeExecutor(rows_sequence=[[]])
    state = SqlAgentState(
        query="不存在的商品价格",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["dim_products"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_PlainRet(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 1
    assert strong_llm.calls == 0
    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == 1
    assert results[0]["row_count"] == 0


async def test_single_row_null_aggregate_triggers_date_out_of_bounds_notice():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["成交额", "下单日期"], "metric_queries": ["GMV"], "value_terms": []},
            {
                "status": "ready",
                "sql": (
                    "SELECT SUM(gmv) AS gmv FROM fact_orders "
                    "WHERE order_date >= '2026-01-01' AND order_date <= '2026-01-31'"
                ),
                "explanation": "统计2026年1月成交总额",
            },
        ]
    )
    strong_llm = _QueueLLM([])

    class _PlainRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            return _sample_bundle()

    executor = _ZeroRowProbeExecutor(rows_sequence=[[{"gmv": None}]])
    state = SqlAgentState(
        query="2026年1月的成交总额是多少?",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_PlainRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 1
    assert strong_llm.calls == 0
    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == 1
    assert results[0]["rows"] == []
    assert results[0]["row_count"] == 0
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "2026-01-01" in notices[0]["message"]
    assert "2025-01-01 ~ 2025-12-31" in notices[0]["message"]


async def test_single_row_zero_count_aggregate_triggers_date_out_of_bounds_notice():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["订单数", "下单日期"], "metric_queries": ["订单量"], "value_terms": []},
            {
                "status": "ready",
                "sql": "SELECT COUNT(*) AS cnt FROM fact_orders WHERE order_date >= '2026-01-01'",
                "explanation": "统计2026年订单数",
            },
        ]
    )
    strong_llm = _QueueLLM([])

    class _PlainRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            return _sample_bundle()

    executor = _ZeroRowProbeExecutor(rows_sequence=[[{"cnt": 0}]])
    state = SqlAgentState(
        query="2026年有多少笔订单",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_PlainRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 1
    assert strong_llm.calls == 0
    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == 1
    assert results[0]["rows"] == []
    assert results[0]["row_count"] == 0
    notices = [e for e in events if e.get("type") == "notice"]
    assert len(notices) == 1
    assert "2026-01-01" in notices[0]["message"]
    assert "2025-01-01 ~ 2025-12-31" in notices[0]["message"]


async def test_single_row_null_aggregate_heals_enum_mismatch():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["渠道", "GMV"], "metric_queries": ["GMV"], "value_terms": ["抖音"]},
            {
                "status": "ready",
                "sql": (
                    "SELECT SUM(o.gmv) AS total_gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "WHERE c.channel_name = '抖音'"
                ),
                "explanation": "查询抖音渠道成交总额",
            },
        ]
    )
    strong_llm = _QueueLLM(
        [
            {
                "sql": (
                    "SELECT SUM(o.gmv) AS total_gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "WHERE c.channel_name = '抖音直播间'"
                ),
                "fix_summary": "将渠道过滤值修正为真实枚举 '抖音直播间'",
            }
        ]
    )

    class _EnumProbeRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            if kwargs.get("value_terms") == ["抖音"] and not kwargs.get("column_queries"):
                return RetrievalBundle(
                    tables=[],
                    metrics=[],
                    join_edges=[],
                    matched_values=[
                        MatchedEnumValue(
                            column_id="retail_demo.dim_channels.channel_name",
                            table_name="dim_channels",
                            column_name="channel_name",
                            value_text="抖音直播间",
                        )
                    ],
                )
            return _expanded_bundle_with_channels()

    executor = _ZeroRowProbeExecutor(rows_sequence=[[{"total_gmv": None}], [{"total_gmv": 340016.62}]])
    state = SqlAgentState(
        query="抖音渠道2025年成交总额",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_channels"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_EnumProbeRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 2
    assert strong_llm.calls == 1
    assert any(e.get("step") == "排查空结果枚举值" for e in events)
    results = [e for e in events if e.get("type") == "result"]
    assert results[-1]["rows"] == [{"total_gmv": 340016.62}]


async def test_single_row_null_aggregate_does_not_retry_when_enum_is_exact_match():
    fast_llm = _QueueLLM(
        [
            {"column_queries": ["渠道", "GMV"], "metric_queries": ["GMV"], "value_terms": ["抖音直播间"]},
            {
                "status": "ready",
                "sql": (
                    "SELECT SUM(o.gmv) AS total_gmv "
                    "FROM fact_orders o JOIN dim_channels c ON o.channel_id = c.channel_id "
                    "WHERE c.channel_name = '抖音直播间' AND o.is_refunded = 1"
                ),
                "explanation": "查询抖音直播间特定条件成交额",
            },
        ]
    )
    strong_llm = _QueueLLM([])

    class _ExactEnumRetriever:
        async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
            if not kwargs.get("column_queries"):
                return RetrievalBundle(
                    tables=[],
                    metrics=[],
                    join_edges=[],
                    matched_values=[
                        MatchedEnumValue(
                            column_id="retail_demo.dim_channels.channel_name",
                            table_name="dim_channels",
                            column_name="channel_name",
                            value_text="抖音直播间",
                        ),
                        MatchedEnumValue(
                            column_id="retail_demo.dim_channels.channel_name",
                            table_name="dim_channels",
                            column_name="channel_name",
                            value_text="天猫旗舰店",
                        ),
                    ],
                )
            return _expanded_bundle_with_channels()

    executor = _ZeroRowProbeExecutor(rows_sequence=[[{"total_gmv": None}]])
    state = SqlAgentState(
        query="抖音直播间退单成交总额",
        knowledge_base_id="retail_demo",
        dialect="postgres",
        allowed_tables=["fact_orders", "dim_channels"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    ctx = SqlAgentContext(
        llm=strong_llm,  # type: ignore[typeddict-item]
        fast_llm=fast_llm,  # type: ignore[typeddict-item]
        retriever=_ExactEnumRetriever(),  # type: ignore[typeddict-item]
        query_executor=executor,  # type: ignore[typeddict-item]
        max_retries=2,
        max_rows=1000,
    )

    events = [
        e async for e in sql_agent_graph.astream(input=state, context=ctx, stream_mode="custom")
    ]

    assert executor.execute_calls == 1
    assert strong_llm.calls == 0
    assert not any(e.get("step") == "排查空结果枚举值" for e in events)
    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == 1
    assert results[0]["rows"] == [{"total_gmv": None}]


def test_chart_builder_sets_y_axis_name_alignment():
    bar_spec = build_chart_spec(
        [
            {"express_company": "京东", "avg_delivery_hours": 6},
            {"express_company": "中通", "avg_delivery_hours": 9},
        ],
        ["express_company", "avg_delivery_hours"],
        title="各快递公司平均签收时长",
    )
    assert bar_spec.chart_type == "bar"
    assert bar_spec.echarts_option["yAxis"]["nameTextStyle"]["align"] == "left"

    line_spec = build_chart_spec(
        [
            {"order_month": "2025-01", "avg_delivery_hours": 6.5},
            {"order_month": "2025-02", "avg_delivery_hours": 7.1},
        ],
        ["order_month", "avg_delivery_hours"],
        title="月度平均签收时长",
    )
    assert line_spec.chart_type == "line"
    assert line_spec.echarts_option["yAxis"]["nameTextStyle"]["align"] == "left"

    dual_spec = build_chart_spec(
        [
            {"order_month": "2025-01", "gmv": 1000, "avg_delivery_hours": 6.5},
            {"order_month": "2025-02", "gmv": 1200, "avg_delivery_hours": 7.1},
        ],
        ["order_month", "gmv", "avg_delivery_hours"],
        title="月度GMV与签收时长",
    )
    assert dual_spec.chart_type == "dual_axis"
    assert dual_spec.echarts_option["yAxis"][0]["nameTextStyle"]["align"] == "left"
    assert dual_spec.echarts_option["yAxis"][1]["nameTextStyle"]["align"] == "right"
