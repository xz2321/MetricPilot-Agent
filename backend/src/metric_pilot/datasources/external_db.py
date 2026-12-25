"""External read-only PostgreSQL, MySQL, StarRocks/Doris, ClickHouse, and SQL Server connector."""

import ipaddress
import socket
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import quote_plus, urlparse

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from metric_pilot.config.errors import (
    classify_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.olap_and_mssql import (
    ClickHouseHttpExecutor,
    MssqlTdsExecutor,
)
from metric_pilot.db.repositories import KnowledgeBaseScope, QueryExecutor
from metric_pilot.ingestion.profiler import (
    ColumnProfile,
    TableProfile,
    _to_iso_date_str,
)
from metric_pilot.security.crypto import build_secret_box
from metric_pilot.security.sql_guard import build_safe_probe_sql, validate_identifier

_BLOCKED_METADATA_HOSTS = frozenset(
    {"metadata.google.internal", "metadata.internal", "metadata"}
)
_LOOPBACK_HOSTS = frozenset({"localhost", "localhost.localdomain", "127.0.0.1", "::1"})
_ALWAYS_BLOCKED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("0.0.0.0/32"),
    ipaddress.ip_network("::/128"),
)


def _is_always_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip_obj in net for net in _ALWAYS_BLOCKED_NETWORKS)


def validate_external_db_host(host: str, port: int, settings: Settings) -> None:
    """Validate an external database host/port against SSRF and self-DB rules."""
    cleaned = (host or "").strip().strip("[]").rstrip(".").lower()
    if not cleaned:
        raise ValueError("外部数据库主机地址不能为空")
    if cleaned in _BLOCKED_METADATA_HOSTS:
        raise ValueError("禁止连接云元数据服务地址")

    # Always block connecting to the platform's own metadata/DW database
    try:
        platform_parsed = urlparse(settings.database_url or "")
        platform_host = (platform_parsed.hostname or "").strip().strip("[]").rstrip(".").lower()
        platform_port = platform_parsed.port or 5432
    except Exception:
        platform_host = ""
        platform_port = 5432

    same_host = cleaned == platform_host or (
        cleaned in _LOOPBACK_HOSTS and platform_host in _LOOPBACK_HOSTS
    )
    if platform_host and same_host and int(port) == int(platform_port):
        raise ValueError("禁止将平台自身数据库作为外部数据源直连")

    allow_private = bool(getattr(settings, "allow_private_external_db", False))
    if not allow_private and cleaned in _LOOPBACK_HOSTS:
        raise ValueError("禁止连接本机回环地址；如确需内网直连请设置 ALLOW_PRIVATE_EXTERNAL_DB=true")

    try:
        ip_literal = ipaddress.ip_address(cleaned)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_always_blocked_ip(ip_literal):
            raise ValueError("禁止连接云元数据、链路本地或未指定 IP 地址")
        if not allow_private and not ip_literal.is_global:
            raise ValueError("禁止连接私有网络或回环地址；如确需内网直连请设置 ALLOW_PRIVATE_EXTERNAL_DB=true")
        return

    try:
        infos = socket.getaddrinfo(cleaned, int(port), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if not allow_private:
            raise ValueError(f"无法解析外部数据库主机地址: {cleaned}") from exc
        return

    addresses = {item[4][0].split("%", 1)[0] for item in infos if item[4]}
    if not addresses and not allow_private:
        raise ValueError(f"未能解析到有效 IP 地址: {cleaned}")
    for addr in addresses:
        ip_val = ipaddress.ip_address(addr)
        if _is_always_blocked_ip(ip_val):
            raise ValueError("目标域名解析到云元数据或受限地址，已拦截")
        if not allow_private and not ip_val.is_global:
            raise ValueError("目标域名解析到私有网络或回环地址，已拦截")


class ExternalDbConfig(BaseModel):
    """Connection parameters for an external read-only datasource."""

    name: str = Field(..., min_length=1, max_length=128)
    dialect: Literal["postgres", "mysql", "starrocks", "doris", "clickhouse", "mssql"]
    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(..., ge=1, le=65535)
    database: str = Field(..., min_length=1, max_length=128)
    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=512)
    schema_name: str | None = Field(default=None, max_length=64)


def build_sqlalchemy_uri(cfg: ExternalDbConfig) -> str:
    """Build a datasource URI with safely URL-encoded credentials."""
    user = quote_plus(cfg.username)
    pwd = quote_plus(cfg.password)
    db = quote_plus(cfg.database)
    if cfg.dialect in {"mysql", "starrocks", "doris"}:
        return f"mysql+aiomysql://{user}:{pwd}@{cfg.host}:{cfg.port}/{db}?charset=utf8mb4"
    if cfg.dialect == "clickhouse":
        return f"clickhouse+http://{user}:{pwd}@{cfg.host}:{cfg.port}/{db}"
    if cfg.dialect == "mssql":
        return f"mssql+pytds://{user}:{pwd}@{cfg.host}:{cfg.port}/{db}"
    return f"postgresql+asyncpg://{user}:{pwd}@{cfg.host}:{cfg.port}/{db}"


def _serialize_val(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _quote_table(dialect: str, schema_name: str, table_name: str) -> str:
    safe_schema = validate_identifier(schema_name)
    safe_table = validate_identifier(table_name)
    if dialect == "mysql":
        return f"`{safe_schema}`.`{safe_table}`"
    return f'"{safe_schema}"."{safe_table}"'


def _connect_args_for_uri(uri: str, timeout_seconds: int = 10) -> dict[str, Any]:
    if uri.startswith("mysql"):
        return {"connect_timeout": int(timeout_seconds)}
    return {"timeout": int(timeout_seconds)}


class ExternalDbConnector:
    """Test connections, list tables, and introspect external PostgreSQL/MySQL schemas."""

    def _create_engine(self, uri: str) -> AsyncEngine:
        return create_async_engine(
            uri,
            pool_pre_ping=True,
            pool_size=1,
            max_overflow=0,
            connect_args=_connect_args_for_uri(uri, 10),
        )

    async def test_connection(self, uri: str, dialect: str) -> dict[str, Any]:
        """Verify connectivity and return the database server version string."""
        if dialect == "clickhouse":
            return await ClickHouseHttpExecutor(uri).test_connection()
        if dialect == "mssql":
            return await MssqlTdsExecutor(uri).test_connection()
        engine = self._create_engine(uri)
        try:
            async with engine.connect() as conn:
                version = await conn.scalar(text("SELECT VERSION()"))
            return {"ok": True, "version": str(version or "")}
        finally:
            await engine.dispose()

    async def list_tables(
        self, uri: str, dialect: str, schema_name: str
    ) -> list[dict[str, Any]]:
        """List base tables and views in the target schema."""
        safe_schema = validate_identifier(schema_name)
        if dialect == "clickhouse":
            return await ClickHouseHttpExecutor(uri, schema_name=safe_schema).list_tables(
                safe_schema
            )
        if dialect == "mssql":
            return await MssqlTdsExecutor(uri, schema_name=safe_schema).list_tables(
                safe_schema
            )
        engine = self._create_engine(uri)
        try:
            async with engine.connect() as conn:
                rows = (
                    await conn.execute(
                        text(
                            "SELECT table_name, table_type "
                            "FROM information_schema.tables "
                            "WHERE table_schema = :schema_name "
                            "AND table_type IN ('BASE TABLE', 'VIEW') "
                            "ORDER BY table_name"
                        ),
                        {"schema_name": safe_schema},
                    )
                ).mappings().all()
            return [
                {
                    "name": str(row["table_name"]),
                    "table_type": str(row["table_type"]),
                }
                for row in rows
            ]
        finally:
            await engine.dispose()

    async def introspect_tables(
        self,
        uri: str,
        dialect: str,
        schema_name: str,
        table_names: list[str],
    ) -> list[TableProfile]:
        """Read column types, keys, row counts, and sample values from an external DB."""
        safe_schema = validate_identifier(schema_name)
        validated_tables = [validate_identifier(name) for name in table_names]
        if not validated_tables:
            return []
        if dialect == "clickhouse":
            return await ClickHouseHttpExecutor(
                uri, schema_name=safe_schema
            ).introspect_tables(safe_schema, validated_tables)
        if dialect == "mssql":
            return await MssqlTdsExecutor(
                uri, schema_name=safe_schema
            ).introspect_tables(safe_schema, validated_tables)

        engine = self._create_engine(uri)
        profiles: list[TableProfile] = []
        try:
            async with engine.connect() as conn:
                for table_name in validated_tables:
                    if dialect == "mysql":
                        col_sql = text(
                            "SELECT column_name, data_type, column_comment AS comment "
                            "FROM information_schema.columns "
                            "WHERE table_schema = :schema_name AND table_name = :table_name "
                            "ORDER BY ordinal_position"
                        )
                    else:
                        col_sql = text(
                            "SELECT column_name, data_type, '' AS comment "
                            "FROM information_schema.columns "
                            "WHERE table_schema = :schema_name AND table_name = :table_name "
                            "ORDER BY ordinal_position"
                        )
                    col_rows = (
                        await conn.execute(
                            col_sql,
                            {"schema_name": safe_schema, "table_name": table_name},
                        )
                    ).mappings().all()
                    if not col_rows:
                        continue

                    pk_cols = await self._fetch_pk_columns(
                        conn, dialect, safe_schema, table_name
                    )
                    fk_map = await self._fetch_fk_map(
                        conn, dialect, safe_schema, table_name
                    )

                    qualified = _quote_table(dialect, safe_schema, table_name)
                    row_count = int(
                        await conn.scalar(text(f"SELECT COUNT(*) FROM {qualified}")) or 0
                    )
                    sample_rows = (
                        await conn.execute(text(f"SELECT * FROM {qualified} LIMIT 500"))
                    ).mappings().all()
                    sample_dicts = [dict(r) for r in sample_rows]

                    col_profiles: list[ColumnProfile] = []
                    time_column: str | None = None
                    min_date: str | None = None
                    max_date: str | None = None
                    has_measure = False

                    for crow in col_rows:
                        cname = str(crow["column_name"])
                        dtype = str(crow["data_type"]).lower()
                        comment = str(crow.get("comment") or "").strip()

                        vals = [r.get(cname) for r in sample_dicts]
                        non_null = [v for v in vals if v is not None]
                        null_ratio = round(
                            (len(sample_dicts) - len(non_null)) / max(len(sample_dicts), 1),
                            4,
                        )
                        distinct_vals = list(
                            dict.fromkeys(_serialize_val(v) for v in non_null)
                        )
                        cardinality = len(distinct_vals)

                        is_date = any(
                            k in dtype for k in ("date", "time", "timestamp")
                        )
                        is_num = any(
                            k in dtype
                            for k in ("int", "numeric", "decimal", "float", "double", "real", "bigint")
                        )

                        ref_col = fk_map.get(cname)
                        if cname in pk_cols:
                            role = "pk"
                        elif ref_col:
                            role = "fk"
                        elif is_date:
                            role = "time"
                            dates = [
                                d
                                for d in (_to_iso_date_str(v) for v in non_null)
                                if d is not None
                            ]
                            if dates and time_column is None:
                                time_column = cname
                                min_date = min(dates)
                                max_date = max(dates)
                        elif is_num:
                            role = "measure"
                            has_measure = True
                        else:
                            role = "dimension"

                        is_text = any(
                            k in dtype for k in ("char", "text", "string", "enum")
                        )
                        is_enum = is_text and role == "dimension" and 2 <= cardinality <= 500
                        enum_vals = [str(v) for v in distinct_vals[:500]] if is_enum else []

                        col_profiles.append(
                            ColumnProfile(
                                name=cname,
                                original_name=comment or cname,
                                data_type=dtype,
                                role=role,  # type: ignore[arg-type]
                                description=comment or cname,
                                aliases=[comment] if comment and comment != cname else [],
                                sample_values=distinct_vals[:8],
                                cardinality=cardinality,
                                null_ratio=null_ratio,
                                is_enum_indexed=is_enum,
                                enum_values=enum_vals,
                                references_column_id=ref_col,
                            )
                        )

                    table_role: Literal["fact", "dimension"] = (
                        "fact"
                        if (has_measure or time_column is not None or row_count >= 50)
                        else "dimension"
                    )
                    profiles.append(
                        TableProfile(
                            name=table_name,
                            source_name=f"{safe_schema}.{table_name}",
                            role=table_role,
                            description=f"外部 {dialect} 表 {safe_schema}.{table_name}（约 {row_count} 行）",
                            row_count=row_count,
                            time_column=time_column,
                            min_date=min_date,
                            max_date=max_date,
                            columns=col_profiles,
                        )
                    )
        finally:
            await engine.dispose()

        return profiles

    async def _fetch_pk_columns(
        self, conn: Any, dialect: str, schema_name: str, table_name: str
    ) -> set[str]:
        del dialect
        rows = (
            await conn.execute(
                text(
                    "SELECT kcu.column_name "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage kcu "
                    "  ON tc.constraint_name = kcu.constraint_name "
                    " AND tc.table_schema = kcu.table_schema "
                    " AND tc.table_name = kcu.table_name "
                    "WHERE tc.constraint_type = 'PRIMARY KEY' "
                    "  AND tc.table_schema = :schema_name "
                    "  AND tc.table_name = :table_name"
                ),
                {"schema_name": schema_name, "table_name": table_name},
            )
        ).scalars().all()
        return {str(c) for c in rows}

    async def _fetch_fk_map(
        self, conn: Any, dialect: str, schema_name: str, table_name: str
    ) -> dict[str, str]:
        if dialect == "mysql":
            rows = (
                await conn.execute(
                    text(
                        "SELECT column_name, referenced_table_name, referenced_column_name "
                        "FROM information_schema.key_column_usage "
                        "WHERE table_schema = :schema_name "
                        "  AND table_name = :table_name "
                        "  AND referenced_table_name IS NOT NULL"
                    ),
                    {"schema_name": schema_name, "table_name": table_name},
                )
            ).mappings().all()
            return {
                str(r["column_name"]): f"{r['referenced_table_name']}.{r['referenced_column_name']}"
                for r in rows
            }

        rows = (
            await conn.execute(
                text(
                    "SELECT kcu.column_name, "
                    "       ccu.table_name AS referenced_table_name, "
                    "       ccu.column_name AS referenced_column_name "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage kcu "
                    "  ON tc.constraint_name = kcu.constraint_name "
                    " AND tc.table_schema = kcu.table_schema "
                    "JOIN information_schema.constraint_column_usage ccu "
                    "  ON tc.constraint_name = ccu.constraint_name "
                    " AND tc.table_schema = ccu.table_schema "
                    "WHERE tc.constraint_type = 'FOREIGN KEY' "
                    "  AND tc.table_schema = :schema_name "
                    "  AND tc.table_name = :table_name"
                ),
                {"schema_name": schema_name, "table_name": table_name},
            )
        ).mappings().all()
        return {
            str(r["column_name"]): f"{r['referenced_table_name']}.{r['referenced_column_name']}"
            for r in rows
        }


class ExternalQueryExecutor:
    """Read-only SQL executor against an external PostgreSQL or MySQL datasource."""

    def __init__(
        self,
        uri: str,
        *,
        dialect: Literal["postgres", "mysql"],
        schema_name: str,
        timeout_ms: int = 15000,
    ) -> None:
        self.uri = uri
        self.dialect = dialect
        self.schema_name = validate_identifier(schema_name)
        self.timeout_ms = int(timeout_ms)

    def _create_engine(self) -> AsyncEngine:
        return create_async_engine(
            self.uri,
            pool_pre_ping=True,
            pool_size=1,
            max_overflow=0,
            connect_args=_connect_args_for_uri(self.uri, 10),
        )

    async def _prepare_connection(
        self, conn: Any, *, timeout_ms: int | None = None
    ) -> None:
        effective_timeout = int(timeout_ms if timeout_ms is not None else self.timeout_ms)
        if self.dialect == "mysql":
            await conn.execute(text(f"USE `{self.schema_name}`"))
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            try:
                await conn.execute(
                    text(f"SET SESSION max_execution_time = {effective_timeout}")
                )
            except Exception:
                pass
        else:
            await conn.execute(text(f"SET LOCAL search_path TO {self.schema_name}"))
            await conn.execute(text("SET LOCAL TRANSACTION READ ONLY"))
            await conn.execute(text(f"SET LOCAL statement_timeout = {effective_timeout}"))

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
        """Probe distinct matching values on an external unindexed column with tight timeout."""
        clean_patterns = [p for p in patterns if p][:6]
        if not clean_patterns:
            return []
        sql = build_safe_probe_sql(
            table_name,
            column_name,
            dialect=self.dialect,
            row_count=row_count,
            pattern_count=len(clean_patterns),
            limit=limit,
        )
        params = {f"p{i}": pat for i, pat in enumerate(clean_patterns)}
        effective_timeout = min(self.timeout_ms, max(100, int(probe_timeout_ms)))
        engine = self._create_engine()
        try:
            async with engine.connect() as conn:
                if self.dialect == "mysql":
                    await self._prepare_connection(conn, timeout_ms=effective_timeout)
                    async with conn.begin():
                        rows = (await conn.execute(text(sql), params)).scalars().all()
                else:
                    async with conn.begin():
                        await self._prepare_connection(conn, timeout_ms=effective_timeout)
                        rows = (await conn.execute(text(sql), params)).scalars().all()
            return [str(v).strip() for v in rows if v is not None and str(v).strip()]
        except Exception:
            return []
        finally:
            await engine.dispose()

    async def explain(self, sql: str) -> None:
        """Run EXPLAIN inside a read-only transaction on the external database."""
        engine = self._create_engine()
        try:
            async with engine.connect() as conn:
                if self.dialect == "mysql":
                    await self._prepare_connection(conn)
                    async with conn.begin():
                        await conn.execute(text(f"EXPLAIN {sql}"))
                else:
                    async with conn.begin():
                        await self._prepare_connection(conn)
                        await conn.execute(text(f"EXPLAIN {sql}"))
        except Exception as exc:
            if is_external_db_connection_error(exc):
                raise classify_external_db_error(
                    exc, dialect=self.dialect, operation="连接外部数据库执行 EXPLAIN"
                ) from exc
            raise
        finally:
            await engine.dispose()

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        """Execute validated SQL inside a read-only transaction with truncation detection."""
        started = time.perf_counter()
        ok = False
        engine = self._create_engine()
        try:
            async with engine.connect() as conn:
                if self.dialect == "mysql":
                    await self._prepare_connection(conn)
                    async with conn.begin():
                        result = await conn.execute(text(sql))
                        columns = list(result.keys())
                        fetch_limit = (
                            effective_limit + 1 if check_truncation else effective_limit
                        )
                        raw_rows = result.mappings().fetchmany(fetch_limit)
                else:
                    async with conn.begin():
                        await self._prepare_connection(conn)
                        result = await conn.execute(text(sql))
                        columns = list(result.keys())
                        fetch_limit = (
                            effective_limit + 1 if check_truncation else effective_limit
                        )
                        raw_rows = result.mappings().fetchmany(fetch_limit)
            ok = True
        except Exception as exc:
            if is_external_db_connection_error(exc):
                raise classify_external_db_error(
                    exc, dialect=self.dialect, operation="查询外部数据库"
                ) from exc
            raise
        finally:
            await engine.dispose()
            try:
                from metric_pilot.config.settings import get_settings
                from metric_pilot.observability.metrics import metrics_registry

                metrics_registry.record_sql_execution(
                    dialect=self.dialect,
                    duration_sec=time.perf_counter() - started,
                    ok=ok,
                    slow_threshold_ms=get_settings().slow_sql_threshold_ms,
                )
            except Exception:
                pass

        has_more = check_truncation and len(raw_rows) > effective_limit
        trimmed = raw_rows[:effective_limit]
        serialized_rows = [
            {key: _serialize_val(val) for key, val in dict(row).items()}
            for row in trimmed
        ]
        return {
            "columns": columns,
            "rows": serialized_rows,
            "row_count": len(serialized_rows),
            "truncated": has_more,
            "row_limit": effective_limit,
        }


def resolve_query_executor(
    scope: KnowledgeBaseScope, dw_session: Any, settings: Settings
) -> QueryExecutor | ExternalQueryExecutor | ClickHouseHttpExecutor | MssqlTdsExecutor:
    """Return local DW QueryExecutor or decrypted external executor for a KB scope."""
    if scope.datasource_kind != "local_dw" and scope.connection_uri_encrypted:
        uri = build_secret_box(settings.app_secret_key or settings.jwt_secret_key).decrypt(
            scope.connection_uri_encrypted
        )
        if scope.dialect == "clickhouse":
            return ClickHouseHttpExecutor(
                uri,
                schema_name=scope.schema_name,
                timeout_ms=settings.sql_timeout_ms,
            )
        if scope.dialect == "mssql":
            return MssqlTdsExecutor(
                uri,
                schema_name=scope.schema_name,
                timeout_ms=settings.sql_timeout_ms,
            )
        dialect: Literal["postgres", "mysql"] = (
            "mysql" if scope.dialect in {"mysql", "starrocks", "doris"} else "postgres"
        )
        return ExternalQueryExecutor(
            uri,
            dialect=dialect,
            schema_name=scope.schema_name,
            timeout_ms=settings.sql_timeout_ms,
        )
    return QueryExecutor(
        dw_session,
        schema_name=scope.schema_name,
        timeout_ms=settings.sql_timeout_ms,
    )
