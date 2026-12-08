"""Tests for benchmark row comparison and retail_benchmark_v1 schema integrity."""

import json
from collections import Counter
from pathlib import Path

from metric_pilot.scripts.evaluate import compare_result_rows
from metric_pilot.security.sql_guard import validate_and_rewrite_sql


def test_compare_result_rows_handles_order_aliases_dates_and_tolerance():
    expected = [
        {"月份": "2025-01", "销售额": 1000.0},
        {"月份": "2025-02", "销售额": 2000.5},
    ]
    actual = [
        {"order_month": "2025-02-01T00:00:00+00:00", "total_gmv": 2000.51},
        {"order_month": "2025-01-01T00:00:00+00:00", "total_gmv": 1000.0},
    ]
    assert compare_result_rows(actual, expected) is True

    wrong = [
        {"order_month": "2025-02", "total_gmv": 2500.0},
        {"order_month": "2025-01", "total_gmv": 1000.0},
    ]
    assert compare_result_rows(wrong, expected) is False


def test_retail_benchmark_dataset_is_valid():
    path = Path(__file__).resolve().parents[2] / "evals" / "retail_benchmark_v1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["knowledge_base_id"] == "retail_demo"
    assert len(data["cases"]) == 12
    ids = [c["id"] for c in data["cases"]]
    assert len(ids) == len(set(ids))


def test_retail_benchmark_v2_100_dataset_integrity():
    path = Path(__file__).resolve().parents[2] / "evals" / "retail_benchmark_v2_100.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["knowledge_base_id"] == "retail_demo"
    cases = data["cases"]
    assert len(cases) == 100

    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))

    cat_counts = Counter(c["category"] for c in cases)
    assert len(cat_counts) == 10
    assert all(count == 10 for count in cat_counts.values())

    allowed_tables = {
        "fact_orders",
        "dim_channels",
        "dim_products",
        "dim_customers",
        "dim_campaigns",
    }
    mode_keys = (
        "gold_sql",
        "expect_analysis",
        "expect_clarification",
        "expect_tool_calls",
        "expect_refusal",
    )
    for case in cases:
        assert case["difficulty"] in {"L1", "L2", "L3"}
        assert sum(1 for k in mode_keys if case.get(k)) == 1
        if case.get("gold_sql"):
            res = validate_and_rewrite_sql(
                case["gold_sql"],
                dialect="postgres",
                allowed_tables=allowed_tables,
                allowed_schema="dw",
                max_rows=1000,
            )
            assert res.referenced_tables
