"""FastAPI application entrypoint, lifespan management, and MCP mounting."""

import hmac
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

from metric_pilot.agents.llm import create_chat_model, create_fast_chat_model
from metric_pilot.agents.llm_runtime import load_active_llm_pair
from metric_pilot.agents.orchestrator import build_orchestrator_graph, make_sql_runner
from metric_pilot.api.routers.admin import admin_router
from metric_pilot.api.routers.alerts import alerts_router
from metric_pilot.api.routers.auth import auth_router
from metric_pilot.api.routers.chat import chat_router
from metric_pilot.api.routers.evals import evals_router
from metric_pilot.api.routers.feedback import feedback_router
from metric_pilot.api.routers.health import health_router
from metric_pilot.api.routers.ingestion import datasource_router, ingestion_router
from metric_pilot.api.routers.knowledge_bases import kb_router
from metric_pilot.api.routers.mcp import mcp_router
from metric_pilot.api.routers.open_api import open_api_router
from metric_pilot.api.routers.reports import reports_router
from metric_pilot.api.routers.sso import sso_router
from metric_pilot.api.routers.subscriptions import subscriptions_router
from metric_pilot.cache.query_cache import query_cache
from metric_pilot.config.logging import configure_logging, get_logger, request_id_var
from metric_pilot.config.settings import Settings, get_settings
from metric_pilot.datasources.drift import SchemaDriftMonitor
from metric_pilot.datasources.external_db import ExternalDbConnector
from metric_pilot.db.bootstrap import ensure_default_admin_and_backfill
from metric_pilot.db.checkpointer import PostgresCheckpointSaver
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.ingestion.job_runner import IngestionJobRunner
from metric_pilot.mcp.client import McpClientManager
from metric_pilot.mcp.server import configure_mcp_runtime, create_mcp_server
from metric_pilot.observability.metrics import metrics_registry
from metric_pilot.observability.tracing import init_tracing
from metric_pilot.reports.scheduler import ReportSubscriptionScheduler
from metric_pilot.retrieval.embeddings import create_embedding_provider
from metric_pilot.security.auth import token_blacklist
from metric_pilot.security.rate_limit import auth_rate_limiter
from metric_pilot.security.startup_guard import enforce_production_security

_DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5175",
    "http://127.0.0.1:5175",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]


def _parse_cors_origins(settings: Settings) -> list[str]:
    """Return an explicit CORS origin whitelist (never wildcard with credentials)."""
    raw = (settings.cors_allowed_origins or "").strip()
    if not raw:
        return list(_DEFAULT_CORS_ORIGINS)
    origins = [
        item.strip().rstrip("/")
        for item in raw.split(",")
        if item.strip() and item.strip() != "*"
    ]
    return origins or list(_DEFAULT_CORS_ORIGINS)


def create_app() -> FastAPI:
    """Construct a FastAPI application instance with an isolated MCPServer manager."""
    local_mcp_server = create_mcp_server()
    local_mcp_app = local_mcp_server.streamable_http_app(streamable_http_path="/mcp")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = get_settings()
        configure_logging()
        init_tracing(settings)
        enforce_production_security(settings)
        auth_rate_limiter.configure_redis(settings.redis_url)
        token_blacklist.configure_redis(settings.redis_url)
        query_cache.configure_redis(settings.redis_url)
        query_cache.configure_limits(
            settings.query_cache_ttl_seconds, settings.query_cache_max_entries
        )

        logger = get_logger(__name__)
        db_manager = DatabaseManager(settings.database_url)
        db_manager.init()
        try:
            await db_manager.init_schema()
            await ensure_default_admin_and_backfill(db_manager, settings)
        except Exception as exc:
            # Allow test environments without live PostgreSQL to still boot FastAPI TestClient
            logger.warning("startup_schema_or_bootstrap_failed", error=str(exc))
        embedding_provider = create_embedding_provider(settings)
        try:
            llm, fast_llm, active_llm_meta = await load_active_llm_pair(db_manager, settings)
        except Exception:
            llm = create_chat_model(settings)
            fast_llm = create_fast_chat_model(settings)
            active_llm_meta = None
        checkpointer = PostgresCheckpointSaver(db_manager)
        orchestrator_graph = build_orchestrator_graph(checkpointer=checkpointer)
        mcp_client = McpClientManager()
        sql_runner = make_sql_runner(
            db_manager, embedding_provider, llm, settings, fast_llm=fast_llm
        )
        external_db_connector = ExternalDbConnector()
        job_runner = IngestionJobRunner(
            db_manager, fast_llm, retention_hours=settings.upload_retention_hours
        )
        subscription_scheduler = ReportSubscriptionScheduler(db_manager, settings)
        drift_monitor = SchemaDriftMonitor(db_manager, settings)
        if settings.run_embedded_workers:
            try:
                await job_runner.start()
                await subscription_scheduler.start()
                await drift_monitor.start()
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
        app.state.active_llm_meta = active_llm_meta
        app.state.checkpointer = checkpointer
        app.state.orchestrator_graph = orchestrator_graph
        app.state.mcp_client = mcp_client
        app.state.sql_runner = sql_runner
        app.state.external_db_connector = external_db_connector
        app.state.job_runner = job_runner
        app.state.subscription_scheduler = subscription_scheduler
        app.state.drift_monitor = drift_monitor

        try:
            async with local_mcp_server.session_manager.run():
                yield
        finally:
            await drift_monitor.stop()
            await subscription_scheduler.stop()
            await job_runner.stop()
            await embedding_provider.aclose()
            await db_manager.close()

    application = FastAPI(
        title="MetricPilot API",
        version="0.3.0",
        description="MetricPilot Multi-Agent ChatBI & NL2SQL 引擎后端 API",
        lifespan=lifespan,
    )

    cors_origins = _parse_cors_origins(get_settings())
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-API-Key", "Accept"],
    )

    @application.middleware("http")
    async def protect_mcp_endpoint(request: Request, call_next):
        path = request.url.path
        if request.method != "OPTIONS" and (path == "/mcp" or path.startswith("/mcp/")):
            runtime_settings = getattr(request.app.state, "settings", None) or get_settings()
            expected_key = (getattr(runtime_settings, "mcp_server_api_key", "") or "").strip()
            if expected_key:
                auth_header = (request.headers.get("Authorization") or "").strip()
                provided = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
                if not provided or not hmac.compare_digest(provided, expected_key):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "MCP API Key 缺失或无效"},
                        headers={"WWW-Authenticate": "Bearer"},
                    )
        return await call_next(request)

    @application.middleware("http")
    async def attach_request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            if request.url.path != "/metrics":
                metrics_registry.record_http_request(
                    request.method,
                    request.url.path,
                    status_code,
                    time.perf_counter() - started,
                )
            request_id_var.reset(token)

    @application.get("/metrics", include_in_schema=False)
    async def prometheus_metrics(request: Request):
        runtime_settings = getattr(request.app.state, "settings", None) or get_settings()
        expected_key = (getattr(runtime_settings, "metrics_api_key", "") or "").strip()
        if expected_key:
            auth_header = (request.headers.get("Authorization") or "").strip()
            provided = (
                auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
            )
            if not provided or not hmac.compare_digest(provided, expected_key):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Metrics API Key 缺失或无效"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return PlainTextResponse(
            metrics_registry.render_prometheus_text(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(sso_router)
    application.include_router(admin_router)
    application.include_router(kb_router)
    application.include_router(chat_router)
    application.include_router(mcp_router)
    application.include_router(ingestion_router)
    application.include_router(datasource_router)
    application.include_router(subscriptions_router)
    application.include_router(alerts_router)
    application.include_router(feedback_router)
    application.include_router(reports_router)
    application.include_router(evals_router)
    application.include_router(open_api_router)
    application.mount("/", local_mcp_app)
    return application


app = create_app()
