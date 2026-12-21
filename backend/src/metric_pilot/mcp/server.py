"""MCPServer exposing MetricPilot knowledge bases, Fast-Path SQL, and Multi-Agent analytics."""

import json
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from mcp.server.mcpserver import MCPServer

from metric_pilot.agents.sql_agent import sql_agent_graph
from metric_pilot.agents.state import SqlAgentContext, SqlAgentState
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.repositories import MetadataRepository
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.retrieval.retriever import PgHybridRetriever
from metric_pilot.tools.time_tools import get_current_time as _get_current_time
from metric_pilot.tools.time_tools import (
    resolve_relative_date_range as _resolve_relative_date_range,
)


@dataclass
class _McpRuntime:
    db_manager: DatabaseManager
    embedding_provider: EmbeddingProvider
    llm: BaseChatModel
    settings: Settings
    fast_llm: BaseChatModel | None = None


_runtime: _McpRuntime | None = None


def configure_mcp_runtime(
    db_manager: DatabaseManager,
    embedding_provider: EmbeddingProvider,
    llm: BaseChatModel,
    settings: Settings,
    *,
    fast_llm: BaseChatModel | None = None,
) -> None:
    """Bind application-level resources for MCPServer tool and resource handlers."""
    global _runtime
    _runtime = _McpRuntime(
        db_manager=db_manager,
        embedding_provider=embedding_provider,
        llm=llm,
        settings=settings,
        fast_llm=fast_llm or llm,
    )


def _require_runtime() -> _McpRuntime:
    if _runtime is None:
        raise RuntimeError("MetricPilot MCP runtime has not been initialized")
    return _runtime


def create_mcp_server() -> MCPServer:
    """Create an MCPServer instance with MetricPilot analytics tools and resources registered."""
    server = MCPServer(
        name="MetricPilot Analytics",
        instructions="MetricPilot 全渠道智能问数与多智能体分析工具集。支持查看知识库 Schema、快速取数及多智能体归因分析。",
    )

    @server.tool()
    async def list_knowledge_bases() -> str:
        """列出当前系统可用的知识库及其包含的数据表和数据库方言。"""
        rt = _require_runtime()
        async with rt.db_manager.session() as session:
            repo = MetadataRepository(session)
            items = await repo.list_knowledge_bases(public_only=True)
            return json.dumps(items, ensure_ascii=False, default=str)

    @server.tool()
    async def query_data(question: str, knowledge_base_id: str = "retail_demo") -> str:
        """通过 Fast-Path SQL Agent 快速查询知识库数据，返回 SQL 与结构化结果行。"""
        rt = _require_runtime()
        async with rt.db_manager.session() as meta_session, rt.db_manager.session() as dw_session:
            repo = MetadataRepository(meta_session)
            scope = await repo.get_knowledge_base_scope(knowledge_base_id)
            if scope is None or scope.visibility != "public":
                return json.dumps(
                    {"error": f"知识库 {knowledge_base_id!r} 不存在或未对外公开"},
                    ensure_ascii=False,
                )

            retriever = PgHybridRetriever(meta_session, rt.embedding_provider)
            executor = resolve_query_executor(scope, dw_session, rt.settings)
            state = SqlAgentState(
                query=question,
                knowledge_base_id=scope.id,
                knowledge_base_name=scope.name,
                dialect="mysql" if scope.dialect == "mysql" else "postgres",
                allowed_tables=sorted(scope.allowed_tables),
                allowed_schema=scope.schema_name,
                max_retries=rt.settings.max_sql_retries,
                retry_count=0,
            )
            ctx = SqlAgentContext(
                llm=rt.llm,
                fast_llm=rt.fast_llm or rt.llm,
                retriever=retriever,
                query_executor=executor,
                max_retries=rt.settings.max_sql_retries,
                max_rows=rt.settings.sql_max_rows,
            )

            payload: dict[str, Any] = {}
            async for evt in sql_agent_graph.astream(
                input=state, context=ctx, stream_mode="custom"
            ):
                if not isinstance(evt, dict):
                    continue
                if evt.get("type") == "sql":
                    payload["sql"] = evt.get("sql")
                    payload["explanation"] = evt.get("explanation")
                elif evt.get("type") == "result":
                    payload["columns"] = evt.get("columns", [])
                    payload["rows"] = evt.get("rows", [])
                    payload["row_count"] = evt.get("row_count", 0)
                    payload["truncated"] = evt.get("truncated", False)
                elif evt.get("type") in {"notice", "error"}:
                    payload[evt["type"]] = evt.get("message", "")
            return json.dumps(payload, ensure_ascii=False, default=str)

    @server.tool()
    async def analyze_question(question: str, knowledge_base_id: str = "retail_demo") -> str:
        """运行多智能体分析引擎，输出结合确定性统计分析、图表类型与业务洞察的综合结果。"""
        from metric_pilot.agents.orchestrator import (
            OrchestratorContext,
            OrchestratorState,
            build_orchestrator_graph,
            make_sql_runner,
        )
        from metric_pilot.mcp.client import McpClientManager

        rt = _require_runtime()
        async with rt.db_manager.session() as meta_session:
            repo = MetadataRepository(meta_session)
            scope = await repo.get_knowledge_base_scope(knowledge_base_id)
            if scope is None or scope.visibility != "public":
                return json.dumps(
                    {"error": f"知识库 {knowledge_base_id!r} 不存在或未对外公开"},
                    ensure_ascii=False,
                )
            catalog = await repo.get_knowledge_base_catalog(knowledge_base_id)
            if catalog is None:
                return json.dumps({"error": f"知识库 {knowledge_base_id!r} 不存在"}, ensure_ascii=False)

        graph = build_orchestrator_graph(checkpointer=None)
        sql_runner = make_sql_runner(
            rt.db_manager,
            rt.embedding_provider,
            rt.llm,
            rt.settings,
            fast_llm=rt.fast_llm or rt.llm,
        )
        state = OrchestratorState(
            query=question,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_name=catalog["name"],
            catalog_summary=json.dumps(catalog, ensure_ascii=False, default=str),
            allow_clarification=False,
            clarification_round=0,
        )
        ctx = OrchestratorContext(
            llm=rt.llm,
            fast_llm=rt.fast_llm or rt.llm,
            sql_runner=sql_runner,
            mcp_client=McpClientManager(),
            max_clarification_rounds=0,
        )

        answer = ""
        sqls: list[str] = []
        chart_type: str | None = None
        rows_preview: list[dict[str, Any]] = []
        analytics_summary: dict[str, Any] = {}

        async for evt in graph.astream(input=state, context=ctx, stream_mode="custom"):
            if not isinstance(evt, dict):
                continue
            etype = evt.get("type")
            if etype == "sql" and evt.get("sql"):
                sqls.append(str(evt["sql"]))
            elif etype == "result":
                rows_preview = list(evt.get("rows", []))[:20]
            elif etype == "chart":
                chart_type = evt.get("chart_type")
            elif etype == "analytics":
                analytics_summary = dict(evt.get("summary", {}))
            elif etype in {"answer", "notice", "error"}:
                answer = str(evt.get("message", ""))

        return json.dumps(
            {
                "answer": answer,
                "sql": sqls,
                "chart_type": chart_type,
                "analytics_summary": analytics_summary,
                "rows_preview": rows_preview,
            },
            ensure_ascii=False,
            default=str,
        )

    @server.tool()
    async def get_current_time(timezone_name: str = "Asia/Shanghai") -> str:
        """获取服务器当前精确日期、时间、星期和时区（默认 Asia/Shanghai）。"""
        return json.dumps(_get_current_time(timezone_name), ensure_ascii=False)

    @server.tool()
    async def resolve_relative_date_range(expression: str) -> str:
        """将相对时间表达（如 今天、昨天、本周、上周、本月、上个月、近7天）换算为明确起止日期。"""
        return json.dumps(_resolve_relative_date_range(expression), ensure_ascii=False)

    @server.resource("kb://{kb_id}/schema", mime_type="application/json")
    async def get_knowledge_base_schema_resource(kb_id: str) -> str:
        """只读资源：返回指定知识库的表结构、时间边界及指标口径目录。"""
        rt = _require_runtime()
        async with rt.db_manager.session() as session:
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(kb_id)
            if scope is None or scope.visibility != "public":
                return json.dumps(
                    {"error": f"知识库 {kb_id!r} 不存在或未对外公开"},
                    ensure_ascii=False,
                )
            catalog = await repo.get_knowledge_base_catalog(kb_id)
            if catalog is None:
                return json.dumps({"error": f"知识库 {kb_id!r} 不存在"}, ensure_ascii=False)
            return json.dumps(catalog, ensure_ascii=False, default=str)

    return server


mcp_server = create_mcp_server()
mcp_app = mcp_server.streamable_http_app(streamable_http_path="/mcp")
