"""Read-only ClickHouse HTTP API and SQL Server (pytds) query executors & introspectors."""

import asyncio
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from metric_pilot.ingestion.profiler import ColumnProfile, TableProfile, _to_iso_date_str
from metric_pilot.security.sql_guard import validate_identifier


def _serialize_cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _parse_uri_components(uri: str) -> dict[str, Any]:
    parsed = urlparse(uri)
    return {
        "scheme": parsed.scheme,
        "host": parsed.hostname or "127.0.0.1",
        "port": parsed.port or (8123 if parsed.scheme.startswith("clickhouse") else 1433),
        "username": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
        "database": unquote((parsed.path or "").lstrip("/")) or (
            "default" if parsed.scheme.startswith("clickhouse") else "master"
        ),
    }


def _build_table_profile(
    table_name: str,
    col_rows: list[dict[str, Any]],
    sample_dicts: list[dict[str, Any]],
    row_count: int,
) -> TableProfile:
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
            (len(sample_dicts) - len(non_null)) / max(len(sample_dicts), 1), 4
        )
        distinct_vals = list(dict.fromkeys(_serialize_cell(v) for v in non_null))
        cardinality = len(distinct_vals)

        is_date = any(k in dtype for k in ("date", "time", "timestamp"))
        is_num = any(
            k in dtype
            for k in ("int", "numeric", "decimal", "float", "double", "real", "money")
        )
        if is_date:
            role = "time"
            dates = [d for d in (_to_iso_date_str(v) for v in non_null) if d is not None]
            if dates and time_column is None:
                time_column = cname
                min_date = min(dates)
                max_date = max(dates)
        elif is_num:
            role = "measure"
            has_measure = True
        else:
            role = "dimension"

        is_text = any(k in dtype for k in ("char", "text", "string", "enum", "fixedstring"))
        is_enum = is_text and role == "dimension" and 2 <= cardinality <= 500
        enum_vals = [str(v) for v in distinct_vals[:500]] if is_enum else []

        col_profiles.append(
            ColumnProfile(
                name=cname,
                original_name=cname,
                data_type=dtype,
                role=role,  # type: ignore[arg-type]
                description=comment or cname,
                aliases=[],
                sample_values=distinct_vals[:5],
                cardinality=cardinality,
                null_ratio=null_ratio,
                is_enum_indexed=is_enum,
                enum_values=enum_vals,
                references_column_id=None,
            )
        )

    return TableProfile(
        name=table_name,
        source_name=table_name,
        role="fact" if has_measure else "dimension",
        description=table_name,
        row_count=row_count,
        time_column=time_column,
        min_date=min_date,
        max_date=max_date,
        managed_upload=False,
        columns=col_profiles,
    )


class ClickHouseHttpExecutor:
    """Read-only ClickHouse HTTP API client enforcing readonly=1 and max_execution_time."""

    def __init__(
        self,
        uri: str,
        *,
        schema_name: str = "default",
        timeout_ms: int = 15000,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        info = _parse_uri_components(uri)
        scheme = "https" if info["scheme"].endswith("https") else "http"
        self.base_url = f"{scheme}://{info['host']}:{info['port']}/"
        self.username = info["username"] or "default"
        self.password = info["password"] or ""
        self.database = schema_name or info["database"] or "default"
        self.timeout_ms = max(1000, int(timeout_ms))
        self._http_client = http_client

    def _headers(self) -> dict[str, str]:
        headers = {"X-ClickHouse-User": self.username}
        if self.password:
            headers["X-ClickHouse-Key"] = self.password
        return headers

    def _params(self, *, readonly: int = 1, timeout_sec: int | None = None) -> dict[str, Any]:
        return {
            "database": self.database,
            "readonly": str(readonly),
            "max_execution_time": str(timeout_sec or max(1, self.timeout_ms // 1000)),
        }

    async def _query_raw(self, sql: str, *, format_json: bool = False) -> tuple[int, str]:
        body = f"{sql.strip().rstrip(';')} FORMAT JSON" if format_json else sql.strip().rstrip(";")
        if self._http_client is not None:
            resp = await self._http_client.post(
                self.base_url,
                params=self._params(readonly=1),
                headers=self._headers(),
                content=body.encode("utf-8"),
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"ClickHouse HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.status_code, resp.text
        async with httpx.AsyncClient(timeout=max(5.0, self.timeout_ms / 1000.0)) as client:
            resp = await client.post(
                self.base_url,
                params=self._params(readonly=1),
                headers=self._headers(),
                content=body.encode("utf-8"),
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"ClickHouse HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.status_code, resp.text

    async def _query_json(self, sql: str) -> tuple[list[str], list[dict[str, Any]]]:
        import json

        _, raw = await self._query_raw(sql, format_json=True)
        parsed = json.loads(raw)
        cols = [str(m["name"]) for m in (parsed.get("meta") or [])]
        rows = [
            {k: _serialize_cell(v) for k, v in dict(r).items()}
            for r in (parsed.get("data") or [])
        ]
        return cols, rows

    async def test_connection(self) -> dict[str, Any]:
        _, raw = await self._query_raw("SELECT version()", format_json=False)
        return {"ok": True, "version": f"ClickHouse {raw.strip()}"}

    async def list_tables(self, schema_name: str) -> list[dict[str, Any]]:
        safe_db = validate_identifier(schema_name or self.database)
        sql = (
            "SELECT name AS table_name, "
            "if(engine = 'View' OR engine = 'MaterializedView', 'VIEW', 'BASE TABLE') AS table_type "
            f"FROM system.tables WHERE database = '{safe_db}' ORDER BY name"
        )
        _, rows = await self._query_json(sql)
        return [
            {"name": str(r["table_name"]), "table_type": str(r["table_type"])}
            for r in rows
        ]

    async def fetch_live_columns(
        self, schema_name: str, table_names: list[str]
    ) -> dict[str, dict[str, str]]:
        if not table_names:
            return {}
        safe_db = validate_identifier(schema_name or self.database)
        sql = (
            "SELECT table, name, type FROM system.columns "
            f"WHERE database = '{safe_db}'"
        )
        _, rows = await self._query_json(sql)
        target = {t.lower() for t in table_names}
        live: dict[str, dict[str, str]] = {}
        for r in rows:
            tname = str(r["table"]).lower()
            if tname in target:
                live.setdefault(tname, {})[str(r["name"]).lower()] = str(r["type"])
        return live

    async def introspect_tables(
        self, schema_name: str, table_names: list[str]
    ) -> list[TableProfile]:
        safe_db = validate_identifier(schema_name or self.database)
        profiles: list[TableProfile] = []
        for tbl in table_names:
            safe_tbl = validate_identifier(tbl)
            _, col_rows = await self._query_json(
                "SELECT name AS column_name, type AS data_type, comment "
                f"FROM system.columns WHERE database = '{safe_db}' AND table = '{safe_tbl}' "
                "ORDER BY position"
            )
            if not col_rows:
                continue
            _, cnt_rows = await self._query_json(
                f"SELECT count() AS cnt FROM `{safe_db}`.`{safe_tbl}`"
            )
            row_count = int(cnt_rows[0]["cnt"]) if cnt_rows else 0
            _, sample_rows = await self._query_json(
                f"SELECT * FROM `{safe_db}`.`{safe_tbl}` LIMIT 500"
            )
            profiles.append(_build_table_profile(safe_tbl, col_rows, sample_rows, row_count))
        return profiles

    async def explain(self, sql: str) -> None:
        await self._query_raw(f"EXPLAIN {sql.strip().rstrip(';')}", format_json=False)

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        started = time.perf_counter()
        ok = False
        try:
            cols, rows = await self._query_json(sql)
            ok = True
        finally:
            try:
                from metric_pilot.config.settings import get_settings
                from metric_pilot.observability.metrics import metrics_registry

                metrics_registry.record_sql_execution(
                    dialect="clickhouse",
                    duration_sec=time.perf_counter() - started,
                    ok=ok,
                    slow_threshold_ms=get_settings().slow_sql_threshold_ms,
                )
            except Exception:
                pass
        has_more = check_truncation and len(rows) > effective_limit
        trimmed = rows[:effective_limit]
        return {
            "columns": cols,
            "rows": trimmed,
            "row_count": len(trimmed),
            "truncated": has_more,
            "row_limit": effective_limit,
        }

    async def probe_distinct_values(
        self,
        table_name: str,
        column_name: str,
        patterns: list[str],
        *,
        limit: int = 12,
        probe_timeout_ms: int = 3000,
    ) -> list[str]:
        del probe_timeout_ms
        clean_patterns = [p.strip() for p in patterns if p and p.strip()]
        if not clean_patterns:
            return []
        safe_db = validate_identifier(self.database)
        safe_tbl = validate_identifier(table_name)
        safe_col = validate_identifier(column_name)
        conds = " OR ".join(
            f"positionCaseInsensitive(toString(`{safe_col}`), '{p.replace(chr(39), '')}') > 0"
            for p in clean_patterns
        )
        sql = (
            f"SELECT DISTINCT toString(`{safe_col}`) AS v "
            f"FROM `{safe_db}`.`{safe_tbl}` WHERE {conds} LIMIT {int(max(1, min(limit, 50)))}"
        )
        try:
            _, rows = await self._query_json(sql)
            return [str(r["v"]).strip() for r in rows if r.get("v") is not None]
        except Exception:
            return []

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
        """Match the shared query executor interface used by SQL Agent zero-row probing."""
        del row_count
        return await self.probe_distinct_values(
            table_name,
            column_name,
            patterns,
            limit=limit,
            probe_timeout_ms=probe_timeout_ms,
        )


class MssqlTdsExecutor:
    """Read-only SQL Server (MSSQL) executor built on pure-Python python-tds."""

    def __init__(
        self,
        uri: str,
        *,
        schema_name: str = "dbo",
        timeout_ms: int = 15000,
    ) -> None:
        info = _parse_uri_components(uri)
        self.host = info["host"]
        self.port = int(info["port"])
        self.username = info["username"]
        self.password = info["password"]
        self.database = info["database"]
        self.schema_name = schema_name or "dbo"
        self.timeout_ms = max(1000, int(timeout_ms))

    def _connect(self):
        import pytds

        timeout_sec = max(2, self.timeout_ms // 1000)
        return pytds.connect(
            server=self.host,
            port=self.port,
            database=self.database,
            user=self.username,
            password=self.password,
            timeout=timeout_sec,
            login_timeout=min(10, timeout_sec),
            autocommit=True,
        )

    def _run_sync(self, fn):
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            return fn(cur)
        finally:
            conn.close()

    async def test_connection(self) -> dict[str, Any]:
        def _op(cur):
            cur.execute("SELECT @@VERSION")
            row = cur.fetchone()
            return str(row[0] if row else "SQL Server")

        ver = await asyncio.to_thread(self._run_sync, _op)
        return {"ok": True, "version": ver.splitlines()[0][:160]}

    async def list_tables(self, schema_name: str) -> list[dict[str, Any]]:
        safe_schema = validate_identifier(schema_name or self.schema_name)

        def _op(cur):
            cur.execute(
                "SELECT TABLE_NAME, TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES "
                "WHERE TABLE_SCHEMA = %s AND TABLE_TYPE IN ('BASE TABLE', 'VIEW') "
                "ORDER BY TABLE_NAME",
                (safe_schema,),
            )
            return [
                {"name": str(r[0]), "table_type": str(r[1])}
                for r in cur.fetchall()
            ]

        return await asyncio.to_thread(self._run_sync, _op)

    async def fetch_live_columns(
        self, schema_name: str, table_names: list[str]
    ) -> dict[str, dict[str, str]]:
        if not table_names:
            return {}
        safe_schema = validate_identifier(schema_name or self.schema_name)
        target = {t.lower() for t in table_names}

        def _op(cur):
            cur.execute(
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE "
                "FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = %s",
                (safe_schema,),
            )
            live: dict[str, dict[str, str]] = {}
            for tbl, col, dtype in cur.fetchall():
                tlow = str(tbl).lower()
                if tlow in target:
                    live.setdefault(tlow, {})[str(col).lower()] = str(dtype)
            return live

        return await asyncio.to_thread(self._run_sync, _op)

    async def introspect_tables(
        self, schema_name: str, table_names: list[str]
    ) -> list[TableProfile]:
        safe_schema = validate_identifier(schema_name or self.schema_name)

        def _op(cur):
            profiles: list[TableProfile] = []
            for tbl in table_names:
                safe_tbl = validate_identifier(tbl)
                cur.execute(
                    "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                    (safe_schema, safe_tbl),
                )
                col_rows = [
                    {"column_name": str(r[0]), "data_type": str(r[1]), "comment": ""}
                    for r in cur.fetchall()
                ]
                if not col_rows:
                    continue
                qualified = f"[{safe_schema}].[{safe_tbl}]"
                cur.execute(f"SELECT COUNT(*) FROM {qualified}")
                cnt_row = cur.fetchone()
                row_count = int(cnt_row[0]) if cnt_row else 0
                cur.execute(f"SELECT TOP 500 * FROM {qualified}")
                cols = [d[0] for d in (cur.description or [])]
                sample_dicts = [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]
                profiles.append(_build_table_profile(safe_tbl, col_rows, sample_dicts, row_count))
            return profiles

        return await asyncio.to_thread(self._run_sync, _op)

    async def explain(self, sql: str) -> None:
        def _op(cur):
            cur.execute("SET PARSEONLY ON")
            try:
                cur.execute(sql)
            finally:
                cur.execute("SET PARSEONLY OFF")

        await asyncio.to_thread(self._run_sync, _op)

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        started = time.perf_counter()
        ok = False

        def _op(cur):
            cur.execute(sql)
            cols = [d[0] for d in (cur.description or [])]
            fetch_limit = effective_limit + 1 if check_truncation else effective_limit
            raw_rows = cur.fetchmany(fetch_limit)
            return cols, raw_rows

        try:
            cols, raw_rows = await asyncio.to_thread(self._run_sync, _op)
            ok = True
        finally:
            try:
                from metric_pilot.config.settings import get_settings
                from metric_pilot.observability.metrics import metrics_registry

                metrics_registry.record_sql_execution(
                    dialect="mssql",
                    duration_sec=time.perf_counter() - started,
                    ok=ok,
                    slow_threshold_ms=get_settings().slow_sql_threshold_ms,
                )
            except Exception:
                pass

        has_more = check_truncation and len(raw_rows) > effective_limit
        trimmed = raw_rows[:effective_limit]
        serialized = [
            {col: _serialize_cell(val) for col, val in zip(cols, row, strict=False)}
            for row in trimmed
        ]
        return {
            "columns": cols,
            "rows": serialized,
            "row_count": len(serialized),
            "truncated": has_more,
            "row_limit": effective_limit,
        }

    async def probe_distinct_values(
        self,
        table_name: str,
        column_name: str,
        patterns: list[str],
        *,
        limit: int = 12,
        probe_timeout_ms: int = 3000,
    ) -> list[str]:
        del probe_timeout_ms
        clean_patterns = [p.strip() for p in patterns if p and p.strip()]
        if not clean_patterns:
            return []
        safe_schema = validate_identifier(self.schema_name)
        safe_tbl = validate_identifier(table_name)
        safe_col = validate_identifier(column_name)
        like_clauses = " OR ".join(f"CAST([{safe_col}] AS NVARCHAR(MAX)) LIKE %s" for _ in clean_patterns)
        sql = (
            f"SELECT DISTINCT TOP {int(max(1, min(limit, 50)))} [{safe_col}] "
            f"FROM [{safe_schema}].[{safe_tbl}] WHERE {like_clauses}"
        )
        params = tuple(f"%{p}%" for p in clean_patterns)

        def _op(cur):
            cur.execute(sql, params)
            return [str(r[0]).strip() for r in cur.fetchall() if r and r[0] is not None]

        try:
            return await asyncio.to_thread(self._run_sync, _op)
        except Exception:
            return []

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
        """Match the shared query executor interface used by SQL Agent zero-row probing."""
        del row_count
        return await self.probe_distinct_values(
            table_name,
            column_name,
            patterns,
            limit=limit,
            probe_timeout_ms=probe_timeout_ms,
        )
