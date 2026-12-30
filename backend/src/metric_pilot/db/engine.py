"""Async PostgreSQL engine, session factory, and schema initialization."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

import metric_pilot.db.models  # noqa: F401
from metric_pilot.db.base import Base


class DatabaseManager:
    """Manage the lifecycle of the PostgreSQL async engine and sessions."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            self.init()
        assert self._engine is not None
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            self.init()
        assert self._session_factory is not None
        return self._session_factory

    def init(self) -> None:
        """Create the async engine and session factory if not already initialized."""
        if self._engine is None:
            self._engine = create_async_engine(
                self._database_url,
                pool_size=10,
                max_overflow=20,
                pool_pre_ping=True,
            )
            self._session_factory = async_sessionmaker(
                self._engine,
                expire_on_commit=False,
                class_=AsyncSession,
            )

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield an AsyncSession and ensure proper cleanup."""
        async with self.session_factory() as db_session:
            yield db_session

    async def init_schema(self) -> None:
        """Idempotently initialize extensions, schemas, ORM tables, and vector/trigram indexes."""
        async with self.engine.begin() as conn:
            # Serialize concurrent cold-start DDL across backend replicas & standalone workers
            await conn.execute(text("SELECT pg_advisory_xact_lock(72491025)"))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS app"))
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS dw"))
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "ALTER TABLE app.ingestion_jobs "
                    "ADD COLUMN IF NOT EXISTS knowledge_base_id VARCHAR(64)"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE app.ingestion_jobs "
                    "ADD COLUMN IF NOT EXISTS knowledge_base_name VARCHAR(128)"
                )
            )
            for tbl in (
                "app.datasources",
                "app.knowledge_bases",
                "app.sessions",
                "app.saved_reports",
                "app.ingestion_drafts",
                "app.ingestion_jobs",
            ):
                await conn.execute(
                    text(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS owner_id VARCHAR(64)")
                )
                short_name = tbl.split(".")[1]
                await conn.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS idx_{short_name}_owner_id "
                        f"ON {tbl} (owner_id)"
                    )
                )
            await conn.execute(
                text(
                    "ALTER TABLE app.knowledge_bases "
                    "ADD COLUMN IF NOT EXISTS visibility VARCHAR(16) NOT NULL DEFAULT 'private'"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE app.users "
                    "ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 1"
                )
            )
            await conn.execute(
                text("ALTER TABLE app.users ADD COLUMN IF NOT EXISTS daily_token_quota INTEGER")
            )
            await conn.execute(
                text("ALTER TABLE app.users ADD COLUMN IF NOT EXISTS sso_provider VARCHAR(32)")
            )
            await conn.execute(
                text("ALTER TABLE app.users ADD COLUMN IF NOT EXISTS sso_subject VARCHAR(256)")
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS idx_users_sso_subject ON app.users (sso_subject)")
            )
            for col_sql in (
                "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS prompt_tokens INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS completion_tokens INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS total_tokens INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS llm_calls INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS estimated_cost_cny DOUBLE PRECISION NOT NULL DEFAULT 0",
            ):
                await conn.execute(text(col_sql))
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_metadata_vectors_embedding_hnsw "
                    "ON app.metadata_vectors USING hnsw (embedding vector_cosine_ops)"
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_enum_value_text_trgm "
                    "ON app.enum_value_index USING gin (value_text gin_trgm_ops)"
                )
            )

    async def ping(self) -> bool:
        """Check whether PostgreSQL is reachable."""
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True

    async def close(self) -> None:
        """Dispose the async engine pool."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None
