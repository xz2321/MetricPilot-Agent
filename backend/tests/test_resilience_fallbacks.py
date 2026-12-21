"""Unit tests for Embedding degradation, fatal LLM fail-fast (401/402/403/429), and external DB errors."""

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from test_api_smoke import TEST_ADMIN, FakeDbManager, FakeMetadataRepo, _collect_sse
from test_mcp_security_and_client import FakeMcpClient

from metric_pilot.agents.autonomous_agent import run_autonomous_diagnosis
from metric_pilot.agents.orchestrator import build_orchestrator_graph
from metric_pilot.agents.sql_agent import sql_agent_graph
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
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
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    LlmFatalApiError,
    classify_external_db_error,
    classify_llm_api_error,
    format_external_db_error,
    reraise_if_fatal_llm_error,
)
from metric_pilot.retrieval.retriever import (
    PgHybridRetriever,
    RetrievalBundle,
    RetrievedColumn,
    RetrievedTable,
)


class _StatusError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def test_classify_llm_api_error_codes_and_non_fatal():
    err_402 = classify_llm_api_error(_StatusError(402, "Error code: 402 - Insufficient Balance"))
    assert err_402 is not None and err_402.status_code == 402
    assert "余额不足" in err_402.user_message

    err_401 = classify_llm_api_error(_StatusError(401, "invalid_api_key"))
    assert err_401 is not None and err_401.status_code == 401
    assert "密钥无效" in err_401.user_message

    err_403 = classify_llm_api_error(_StatusError(403, "PermissionDeniedError"))
    assert err_403 is not None and err_403.status_code == 403
    assert "无访问权限" in err_403.user_message

    err_429 = classify_llm_api_error(_StatusError(429, "Rate limit reached"))
    assert err_429 is not None and err_429.status_code == 429
    assert "限流" in err_429.user_message

    # Normal JSON / business errors must NOT be flagged as fatal
    assert classify_llm_api_error(ValueError("bad json")) is None
    with pytest.raises(LlmFatalApiError) as exc_info:
        reraise_if_fatal_llm_error(RuntimeError("Error code: 402 - Insufficient Balance"))
    assert exc_info.value.status_code == 402


def test_classify_and_sanitize_external_db_errors():
    auth_pg = classify_external_db_error(
        RuntimeError("password authentication failed for user 'readonly'")
    )
    assert auth_pg.category == "auth_failed"
    assert auth_pg.is_connection_error is True
    assert "认证失败" in auth_pg.user_message

    auth_mysql = classify_external_db_error(
        RuntimeError("(1045, \"Access denied for user 'bi'@'10.0.0.1'\")")
    )
    assert auth_mysql.category == "auth_failed"

    refused = classify_external_db_error(ConnectionRefusedError("Connection refused"))
    assert refused.category == "host_unreachable"
    assert refused.is_connection_error is True

    timeout_conn = classify_external_db_error(TimeoutError("connect timed out"))
    assert timeout_conn.category == "connect_timeout"

    timeout_sql = classify_external_db_error(
        RuntimeError("canceling statement due to statement timeout")
    )
    assert timeout_sql.category == "query_timeout"
    assert "超时" in timeout_sql.user_message

    db_missing = classify_external_db_error(RuntimeError("Unknown database 'ghost_db'"))
    assert db_missing.category == "db_not_found"

    perm = classify_external_db_error(RuntimeError("permission denied for table fact_orders"))
    assert perm.category == "permission_denied"

    ssl_err = classify_external_db_error(RuntimeError("SSL certificate verify failed"))
    assert ssl_err.category == "ssl_error"

    # Normal SQL column error remains non-connection so SQL self-correction still triggers
    sql_err = classify_external_db_error(
        RuntimeError("column 'bad_col' does not exist in postgresql://alice:supersecret@db/main"),
        operation="查询外部数据库",
    )
    assert sql_err.is_connection_error is False
    assert "supersecret" not in sql_err.user_message
    assert "***" in sql_err.user_message
    assert "查询外部数据库失败" in format_external_db_error(
        RuntimeError("syntax error at or near 'FROM'"), operation="查询外部数据库"
    )


class _ScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> "_ScalarResult":
        return self

    def all(self) -> list[Any]:
        return list(self._items)


class _FakeEmbeddingFailProvider:
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        del texts
        raise RuntimeError("502 Bad Gateway: embedding service unavailable")


class _FakeKeywordSession:
    """Minimal AsyncSession mock returning metadata rows for keyword fallback assertions."""

    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, stmt: Any) -> _ScalarResult:
        self.calls += 1
        sql_text = str(stmt)
        if "table_meta" in sql_text:
            if "table_meta.name," in sql_text:
                return _ScalarResult(
                    [
                        SimpleNamespace(
                            id="tbl_orders",
                            name="fact_orders",
                            role="fact",
                            description="订单表",
                            row_count=100,
                            time_column="order_date",
                            min_date="2025-01-01",
                            max_date="2025-12-31",
                        )
                    ]
                )
            return _ScalarResult(["tbl_orders"])
        if "column_meta" in sql_text:
            if "column_meta.table_id," in sql_text:
                return _ScalarResult(
                    [
                        SimpleNamespace(
                            id="tbl_orders.gmv",
                            table_id="tbl_orders",
                            name="gmv",
                            data_type="numeric",
                            role="measure",
                            description="成交总额",
                            aliases=["GMV"],
                            sample_values=[100.0],
                            references_column_id=None,
                        )
                    ]
                )
            return _ScalarResult(["tbl_orders.gmv"])
        if "metric_meta" in sql_text:
            if "metric_meta.name," in sql_text:
                return _ScalarResult(
                    [
                        SimpleNamespace(
                            id="m_gmv",
                            name="GMV",
                            aliases=["成交额"],
                            description="成交总额",
                            formula_sql="SUM(gmv)",
                            dependent_columns=["fact_orders.gmv"],
                        )
                    ]
                )
            return _ScalarResult(["m_gmv"])
        return _ScalarResult([])


async def test_pg_hybrid_retriever_degrades_to_keyword_on_embedding_error():
    session = _FakeKeywordSession()
    retriever = PgHybridRetriever(session, _FakeEmbeddingFailProvider())  # type: ignore[arg-type]
    bundle = await retriever.retrieve(
        kb_id="retail_demo",
        column_queries=["gmv"],
        metric_queries=["GMV"],
        value_terms=[],
    )
    assert bundle.degraded_notice
    assert "降级" in bundle.degraded_notice
    assert any(t.name == "fact_orders" for t in bundle.tables)
    assert any(m.name == "GMV" for m in bundle.metrics)


class _DegradedBundleRetriever:
    async def retrieve(self, **kwargs: Any) -> RetrievalBundle:
        del kwargs
        return RetrievalBundle(
            tables=[
                RetrievedTable(
                    id="retail_demo.fact_orders",
                    name="fact_orders",
                    role="fact",
                    description="订单表",
                    row_count=100,
                    time_column="order_date",
                    min_date="2025-01-01",
                    max_date="2025-12-31",
                    columns=[
                        RetrievedColumn(
                            id="retail_demo.fact_orders.gmv",
                            table_id="retail_demo.fact_orders",
                            name="gmv",
                            data_type="numeric",
                            role="measure",
                            description="GMV",
                        )
                    ],
                )
            ],
            metrics=[],
            join_edges=[],
            matched_values=[],
            degraded_notice="向量检索服务（Embedding）当前不可用或超时，已自动降级为关键词与枚举匹配检索，召回范围可能略有偏差。",
        )


class _SequenceLLM:
    def __init__(self, outputs: list[str]) -> None:
        self._outputs = list(outputs)
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        del messages
        item = self._outputs[self.calls]
        self.calls += 1
        return AIMessage(content=item)


class _OkExecutor:
    async def explain(self, sql: str) -> None:
        del sql

    async def execute(self, sql: str, *, effective_limit: int, check_truncation: bool) -> dict[str, Any]:
        del sql, effective_limit, check_truncation
        return {
            "columns": ["gmv"],
            "rows": [{"gmv": 100.0}],
            "row_count": 1,
            "truncated": False,
            "row_limit": 100,
        }


class _FailingExtExecutor:
    async def explain(self, sql: str) -> None:
        del sql
        raise ExternalDbFriendlyError(
            "auth_failed",
            "外部数据库认证失败（用户名或密码错误，或当前 IP 未获授权访问），请核对连接凭据与账号白名单。",
            is_connection_error=True,
        )

    async def execute(self, sql: str, *, effective_limit: int, check_truncation: bool) -> dict[str, Any]:
        del sql, effective_limit, check_truncation
        return {}


async def test_sql_agent_emits_embedding_notice_and_fast_fails_external_db():
    # 1. Embedding degraded notice emitted while query still succeeds
    events_ok: list[dict[str, Any]] = []
    llm_ok = _SequenceLLM(
        [
            '{"column_queries": ["gmv"], "metric_queries": ["GMV"], "value_terms": []}',
            '{"status": "ready", "sql": "SELECT SUM(gmv) AS gmv FROM fact_orders", "explanation": "ok"}',
        ]
    )
    ctx_ok = SqlAgentContext(
        llm=llm_ok,  # type: ignore[arg-type]
        fast_llm=llm_ok,  # type: ignore[arg-type]
        retriever=_DegradedBundleRetriever(),
        query_executor=_OkExecutor(),  # type: ignore[arg-type]
        max_retries=2,
        max_rows=100,
    )
    state = SqlAgentState(
        query="总GMV是多少",
        knowledge_base_id="retail_demo",
        knowledge_base_name="零售库",
        dialect="postgres",
        allowed_tables=["fact_orders"],
        allowed_schema="dw",
        max_retries=2,
        retry_count=0,
    )
    async for evt in sql_agent_graph.astream(input=state, context=ctx_ok, stream_mode="custom"):
        events_ok.append(evt)

    notices = [e for e in events_ok if e.get("type") == "notice" and e.get("kind") == "embedding_degraded"]
    assert len(notices) == 1
    assert any(e.get("type") == "result" and e.get("rows") == [{"gmv": 100.0}] for e in events_ok)

    # 2. External DB auth/connectivity error fails fast with ZERO SQL-rewrite retries
    events_err: list[dict[str, Any]] = []
    llm_no_retry = _SequenceLLM(
        [
            '{"column_queries": ["gmv"], "metric_queries": ["GMV"], "value_terms": []}',
            '{"status": "ready", "sql": "SELECT SUM(gmv) AS gmv FROM fact_orders", "explanation": "ok"}',
        ]
    )
    ctx_err = SqlAgentContext(
        llm=llm_no_retry,  # type: ignore[arg-type]
        fast_llm=llm_no_retry,  # type: ignore[arg-type]
        retriever=_DegradedBundleRetriever(),
        query_executor=_FailingExtExecutor(),  # type: ignore[arg-type]
        max_retries=2,
        max_rows=100,
    )
    async for evt in sql_agent_graph.astream(input=state, context=ctx_err, stream_mode="custom"):
        events_err.append(evt)

    assert llm_no_retry.calls == 2  # Never entered correct_sql loop
    errors = [e for e in events_err if e.get("type") == "error"]
    assert len(errors) == 1
    assert "认证失败" in errors[0]["message"]


class _Always402LLM:
    def __init__(self) -> None:
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        del messages
        self.calls += 1
        raise _StatusError(402, "Error code: 402 - Insufficient Balance")


async def test_autonomous_agent_and_chat_api_fail_fast_on_402():
    # Direct autonomous agent raises immediately on profiler call (no wasted SQL cards!)
    llm_402 = _Always402LLM()
    sql_calls = 0

    async def _sql_spy(sub_query: str, state: dict[str, Any], writer: Any) -> dict[str, Any]:
        nonlocal sql_calls
        del sub_query, state, writer
        sql_calls += 1
        return {}

    runtime = SimpleNamespace(
        stream_writer=lambda _evt: None,
        context={"llm": llm_402, "fast_llm": llm_402, "sql_runner": _sql_spy},
    )
    with pytest.raises(LlmFatalApiError) as exc_info:
        await run_autonomous_diagnosis(
            {
                "query": "",
                "knowledge_base_id": "retail_demo",
                "knowledge_base_name": "零售库",
                "catalog_summary": "{}",
            },
            runtime,
        )
    assert exc_info.value.status_code == 402
    assert llm_402.calls == 1
    assert sql_calls == 0

    # /api/chat surfaces clear Chinese HTTP 402 error via SSE
    app = create_app()
    fake_db = FakeDbManager()
    fake_repo = FakeMetadataRepo()
    fake_llm = _Always402LLM()
    graph = build_orchestrator_graph(MemorySaver())

    app.dependency_overrides[get_db_manager] = lambda: fake_db
    app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    app.dependency_overrides[get_metadata_repository] = lambda: fake_repo
    app.dependency_overrides[get_llm] = lambda: fake_llm
    app.dependency_overrides[get_fast_llm] = lambda: fake_llm
    app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()
    app.dependency_overrides[get_orchestrator_graph] = lambda: graph
    app.dependency_overrides[get_sql_runner] = lambda: _sql_spy

    with TestClient(app) as client:
        events = _collect_sse(
            client,
            {
                "query": "2025年总GMV",
                "knowledge_base_id": "retail_demo",
                "session_id": "sess_402_test",
            },
        )

    error_evts = [e for e in events if e.get("type") == "error"]
    assert len(error_evts) == 1
    assert "余额不足" in error_evts[0]["message"]
    assert "402" in error_evts[0]["message"]
    assert fake_llm.calls == 1
    assert sql_calls == 0
