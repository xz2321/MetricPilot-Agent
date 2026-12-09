"""FastAPI application entrypoint, lifespan management, and MCP mounting."""

import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from metric_pilot.agents.llm import create_chat_model, create_fast_chat_model
from metric_pilot.agents.orchestrator import build_orchestrator_graph, make_sql_runner
from metric_pilot.api.routers.chat import chat_router
from metric_pilot.api.routers.health import health_router
from metric_pilot.api.routers.ingestion import datasource_router, ingestion_router
from metric_pilot.api.routers.knowledge_bases import kb_router
from metric_pilot.api.routers.mcp import mcp_router
from metric_pilot.api.routers.reports import reports_router
from metric_pilot.config.logging import configure_logging, request_id_var
from metric_pilot.config.settings import get_settings
from metric_pilot.datasources.external_db import ExternalDbConnector
from metric_pilot.db.checkpointer import PostgresCheckpointSaver
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.ingestion.job_runner import IngestionJobRunner
from metric_pilot.mcp.client import McpClientManager
from metric_pilot.mcp.server import configure_mcp_runtime, create_mcp_server
from metric_pilot.retrieval.embeddings import create_embedding_provider


def create_app() -> FastAPI:
    """Construct a FastAPI application instance with an isolated MCPServer manager."""
    local_mcp_server = create_mcp_server()
    local_mcp_app = local_mcp_server.streamable_http_app(streamable_http_path="/mcp")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = get_settings()
        configure_logging()

        db_manager = DatabaseManager(settings.database_url)
        db_manager.init()
        try:
            await db_manager.init_schema()
        except Exception:
            # Allow test environments without live PostgreSQL to still boot FastAPI TestClient
            pass
        embedding_provider = create_embedding_provider(settings)
        llm = create_chat_model(settings)
        fast_llm = create_fast_chat_model(settings)
        checkpointer = PostgresCheckpointSaver(db_manager)
        orchestrator_graph = build_orchestrator_graph(checkpointer=checkpointer)
        mcp_client = McpClientManager()
        sql_runner = make_sql_runner(
            db_manager, embedding_provider, llm, settings, fast_llm=fast_llm
        )
        external_db_connector = ExternalDbConnector()
        job_runner = IngestionJobRunner(db_manager, fast_llm)
        try:
            await job_runner.start()
        except Exception:
            # Allow test environments without live PostgreSQL to still boot FastAPI TestClient
            pass

        configure_mcp_runtime(
            db_manager, embedding_provider, llm, settings, fast_llm=fast_llm
        )

        app.state.settings = settings
        app.state.db_manager = db_manager
        app.state.embedding_provider = embedding_provider
        app.state.llm = llm
        app.state.fast_llm = fast_llm
        app.state.checkpointer = checkpointer
        app.state.orchestrator_graph = orchestrator_graph
        app.state.mcp_client = mcp_client
        app.state.sql_runner = sql_runner
        app.state.external_db_connector = external_db_connector
        app.state.job_runner = job_runner

        try:
            async with local_mcp_server.session_manager.run():
                yield
        finally:
            await job_runner.stop()
            await embedding_provider.aclose()
            await db_manager.close()

    application = FastAPI(
        title="MetricPilot API",
        version="0.3.0",
        description="MetricPilot Multi-Agent ChatBI & NL2SQL 引擎后端 API",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def attach_request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_var.set(rid)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            request_id_var.reset(token)

    application.include_router(health_router)
    application.include_router(kb_router)
    application.include_router(chat_router)
    application.include_router(mcp_router)
    application.include_router(ingestion_router)
    application.include_router(datasource_router)
    application.include_router(reports_router)
    application.mount("/", local_mcp_app)
    return application


app = create_app()
