"""Tests for external DB URI building, SecretBox encryption, and ExternalQueryExecutor."""

from typing import Any

from cryptography.fernet import Fernet

from metric_pilot.datasources.external_db import (
    ExternalDbConfig,
    ExternalQueryExecutor,
    build_sqlalchemy_uri,
)
from metric_pilot.security.crypto import SecretBox


def test_build_sqlalchemy_uri_and_secret_box():
    pg_cfg = ExternalDbConfig(
        name="prod-pg",
        dialect="postgres",
        host="db.internal",
        port=5432,
        database="analytics",
        username="ro_user",
        password="p@ss/word:1",
        schema_name="sales",
    )
    pg_uri = build_sqlalchemy_uri(pg_cfg)
    assert pg_uri.startswith("postgresql+asyncpg://ro_user:p%40ss%2Fword%3A1@db.internal:5432/analytics")

    my_cfg = ExternalDbConfig(
        name="prod-mysql",
        dialect="mysql",
        host="mysql.internal",
        port=3306,
        database="shop_dw",
        username="ro",
        password="secret",
    )
    my_uri = build_sqlalchemy_uri(my_cfg)
    assert my_uri.startswith("mysql+aiomysql://ro:secret@mysql.internal:3306/shop_dw")

    box = SecretBox(Fernet.generate_key().decode())
    token = box.encrypt(pg_uri)
    assert token != pg_uri
    assert box.decrypt(token) == pg_uri


class _FakeMappingsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchmany(self, n: int) -> list[dict[str, Any]]:
        return self._rows[:n]


class _FakeResult:
    def __init__(self, cols: list[str], rows: list[dict[str, Any]]) -> None:
        self._cols = cols
        self._rows = rows

    def keys(self) -> list[str]:
        return self._cols

    def mappings(self) -> _FakeMappingsResult:
        return _FakeMappingsResult(self._rows)


class _FakeAsyncContext:
    def __init__(self, obj: Any) -> None:
        self._obj = obj

    async def __aenter__(self) -> Any:
        return self._obj

    async def __aexit__(self, *args: Any) -> None:
        return None


class _FakeConn:
    def __init__(self, statements: list[str], rows: list[dict[str, Any]]) -> None:
        self.statements = statements
        self.rows = rows

    async def execute(self, stmt: Any) -> _FakeResult:
        self.statements.append(str(stmt))
        return _FakeResult(["region", "gmv"], self.rows)

    def begin(self) -> _FakeAsyncContext:
        return _FakeAsyncContext(self)


class _FakeEngine:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.statements: list[str] = []
        self.rows = rows
        self.disposed = False

    def connect(self) -> _FakeAsyncContext:
        return _FakeAsyncContext(_FakeConn(self.statements, self.rows))

    def begin(self) -> _FakeAsyncContext:
        return _FakeAsyncContext(_FakeConn(self.statements, self.rows))

    async def dispose(self) -> None:
        self.disposed = True


async def test_external_query_executor_postgres_and_mysql(monkeypatch):
    rows = [{"region": "华东", "gmv": 100.0}, {"region": "华北", "gmv": 80.0}]

    pg_exec = ExternalQueryExecutor("postgresql+asyncpg://u:p@h:5432/d", dialect="postgres", schema_name="sales")
    fake_pg = _FakeEngine(rows)
    monkeypatch.setattr(pg_exec, "_create_engine", lambda: fake_pg)
    await pg_exec.explain("SELECT region, gmv FROM orders")
    assert any("SET LOCAL TRANSACTION READ ONLY" in s for s in fake_pg.statements)
    assert any("EXPLAIN SELECT region, gmv FROM orders" in s for s in fake_pg.statements)
    assert fake_pg.disposed is True

    my_exec = ExternalQueryExecutor("mysql+aiomysql://u:p@h:3306/d", dialect="mysql", schema_name="shop_dw")
    fake_my = _FakeEngine(rows)
    monkeypatch.setattr(my_exec, "_create_engine", lambda: fake_my)
    out = await my_exec.execute(
        "SELECT region, gmv FROM orders LIMIT 2", effective_limit=1, check_truncation=True
    )
    assert any("USE `shop_dw`" in s for s in fake_my.statements)
    assert any("SET TRANSACTION READ ONLY" in s for s in fake_my.statements)
    assert out["truncated"] is True
    assert out["row_count"] == 1
    assert fake_my.disposed is True
