"""FastAPI dependency providers for database sessions, retrieval, execution, and agents."""

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, Request
from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.agents.orchestrator import SqlRunnerFn
from metric_pilot.config.settings import Settings, get_settings
from metric_pilot.datasources.external_db import ExternalDbConnector
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.repositories import MetadataRepository, QueryExecutor
from metric_pilot.ingestion.job_runner import IngestionJobRunner
from metric_pilot.mcp.client import McpClientManager
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.retrieval.retriever import HybridRetriever, PgHybridRetriever


def get_app_settings() -> Settings:
    return get_settings()


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db_manager


def get_embedding_provider(request: Request) -> EmbeddingProvider:
    return request.app.state.embedding_provider


def get_llm(request: Request) -> BaseChatModel:
    return request.app.state.llm


def get_fast_llm(request: Request) -> BaseChatModel:
    if (
        get_llm in request.app.dependency_overrides
        and get_fast_llm not in request.app.dependency_overrides
    ):
        override = request.app.dependency_overrides[get_llm]
        return override()
    return getattr(request.app.state, "fast_llm", None) or request.app.state.llm


def get_orchestrator_graph(request: Request) -> Any:
    return request.app.state.orchestrator_graph


def get_mcp_client(request: Request) -> McpClientManager:
    return request.app.state.mcp_client


def get_sql_runner(request: Request) -> SqlRunnerFn:
    return request.app.state.sql_runner


def get_job_runner(request: Request) -> IngestionJobRunner:
    return request.app.state.job_runner


def get_external_db_connector(request: Request) -> ExternalDbConnector:
    return request.app.state.external_db_connector


async def get_meta_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncIterator[AsyncSession]:
    async with db_manager.session() as session:
        yield session


async def get_dw_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncIterator[AsyncSession]:
    async with db_manager.session() as session:
        yield session


def get_metadata_repository(
    session: Annotated[AsyncSession, Depends(get_meta_session)],
) -> MetadataRepository:
    return MetadataRepository(session)


def get_query_executor(
    session: Annotated[AsyncSession, Depends(get_dw_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> QueryExecutor:
    return QueryExecutor(session, schema_name="dw", timeout_ms=settings.sql_timeout_ms)


def get_retriever(
    session: Annotated[AsyncSession, Depends(get_meta_session)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> HybridRetriever:
    return PgHybridRetriever(session, embedding_provider)
