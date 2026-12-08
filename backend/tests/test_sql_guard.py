"""Tests for the multi-dialect sqlglot AST SQL guard."""

import pytest

from metric_pilot.security.sql_guard import (
    SqlGuardError,
    validate_and_rewrite_sql,
    validate_identifier,
)

ALLOWED = {"fact_orders", "dim_products", "dim_channels", "dim_customers"}


def test_validate_identifier():
    assert validate_identifier("dw") == "dw"
    assert validate_identifier("fact_orders_2025") == "fact_orders_2025"
    for bad in ("", "1bad", "dw;drop", "dw-schema", "a" * 64):
        with pytest.raises(SqlGuardError):
            validate_identifier(bad)


@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM fact_orders",
        "SELECT o.order_id, p.category FROM dw.fact_orders o JOIN dim_products p ON o.sku_id = p.sku_id",
        "WITH top_prod AS (SELECT sku_id, SUM(gmv) AS total FROM fact_orders GROUP BY sku_id) SELECT * FROM top_prod",
        "SELECT order_id FROM fact_orders UNION ALL SELECT order_id FROM fact_orders",
        "SELECT * FROM (SELECT order_id FROM fact_orders) sub",
        "SELECT 'DELETE FROM app.datasources' AS note FROM fact_orders",
    ],
)
def test_allows_valid_readonly_queries(dialect, sql):
    result = validate_and_rewrite_sql(
        sql,
        dialect=dialect,
        allowed_tables=ALLOWED,
        allowed_schema="dw",
        max_rows=1000,
    )
    assert result.effective_limit == 1000
    assert result.check_truncation is True
    assert "fact_orders" in result.referenced_tables


def test_limit_rewriting_caps_and_preserves():
    capped = validate_and_rewrite_sql(
        "SELECT * FROM fact_orders LIMIT 5000",
        dialect="postgres",
        allowed_tables=ALLOWED,
        max_rows=1000,
    )
    assert capped.effective_limit == 1000
    assert capped.check_truncation is True
    assert "LIMIT 1001" in capped.sql

    preserved = validate_and_rewrite_sql(
        "SELECT * FROM fact_orders LIMIT 5",
        dialect="postgres",
        allowed_tables=ALLOWED,
        max_rows=1000,
    )
    assert preserved.effective_limit == 5
    assert preserved.check_truncation is False
    assert "LIMIT 5" in preserved.sql


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", ""),
        ("postgres", "   "),
        ("postgres", "SELECT * FROM fact_orders; SELECT * FROM dim_products"),
        ("postgres", "INSERT INTO fact_orders (order_id) VALUES ('X')"),
        ("postgres", "UPDATE fact_orders SET gmv = 0"),
        ("postgres", "DELETE FROM fact_orders"),
        ("postgres", "DROP TABLE fact_orders"),
        ("postgres", "ALTER TABLE fact_orders ADD COLUMN x INT"),
        ("postgres", "CREATE TABLE bad (id INT)"),
        ("postgres", "COPY fact_orders TO '/tmp/out.csv'"),
        ("postgres", "SELECT * INTO temp_tbl FROM fact_orders"),
        ("postgres", "SELECT * FROM fact_orders FOR UPDATE"),
        ("postgres", "SELECT pg_sleep(5) FROM fact_orders"),
        ("postgres", "SELECT pg_read_file('/etc/passwd') FROM fact_orders"),
        ("postgres", "SELECT * FROM dblink('host=127.0.0.1', 'SELECT 1') AS t(a int)"),
        ("mysql", "SELECT LOAD_FILE('/etc/passwd') FROM fact_orders"),
        ("mysql", "SELECT SLEEP(5) FROM fact_orders"),
        ("postgres", "SELECT * FROM app.datasources"),
        ("postgres", "SELECT * FROM pg_catalog.pg_tables"),
        ("postgres", "SELECT * FROM information_schema.tables"),
        ("postgres", "SELECT * FROM secret_table"),
        ("postgres", "WITH evil AS (SELECT * FROM secret_table) SELECT * FROM evil"),
        ("postgres", "SELECT * FROM fact_orders WHERE customer_id IN (SELECT id FROM secret_table)"),
        ("postgres", "SELECT 1"),
    ],
)
def test_rejects_unsafe_or_out_of_scope_sql(dialect, sql):
    with pytest.raises(SqlGuardError):
        validate_and_rewrite_sql(
            sql,
            dialect=dialect,
            allowed_tables=ALLOWED,
            allowed_schema="dw",
            max_rows=1000,
        )
