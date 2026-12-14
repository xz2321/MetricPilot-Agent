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


def test_compare_result_rows_handles_extra_columns_and_wide_vs_long_summary():
    expected_diff = [
        {"category": "智能穿戴", "q4_minus_q3_gmv": 27525.52},
        {"category": "家居生活", "q4_minus_q3_gmv": 20140.26},
        {"category": "个人护理", "q4_minus_q3_gmv": 17656.14},
        {"category": "音频设备", "q4_minus_q3_gmv": 1119.26},
    ]
    actual_with_extras = [
        {"category": "个人护理", "q3_gmv": 72507.6, "q4_gmv": 90163.74, "q4_minus_q3": 17656.14},
        {"category": "家居生活", "q3_gmv": 59446.3, "q4_gmv": 79586.56, "q4_minus_q3": 20140.26},
        {"category": "智能穿戴", "q3_gmv": 137364.2, "q4_gmv": 164889.72, "q4_minus_q3": 27525.52},
        {"category": "音频设备", "q3_gmv": 127369.7, "q4_gmv": 128488.96, "q4_minus_q3": 1119.26},
    ]
    assert compare_result_rows(actual_with_extras, expected_diff) is True

    wrong_extra_val = [dict(r) for r in actual_with_extras]
    wrong_extra_val[0]["q4_minus_q3"] = 99999.0
    assert compare_result_rows(wrong_extra_val, expected_diff) is False

    expected_wide = [{"campaign_orders": 722, "non_campaign_orders": 1738}]
    actual_long = [
        {"promotion_flag": "参与促销活动", "order_count": 722},
        {"promotion_flag": "未参与促销活动", "order_count": 1738},
    ]
    assert compare_result_rows(actual_long, expected_wide) is True
    assert (
        compare_result_rows(
            [
                {"promotion_flag": "参与促销活动", "order_count": 700},
                {"promotion_flag": "未参与促销活动", "order_count": 1738},
            ],
            expected_wide,
        )
        is False
    )
    assert (
        compare_result_rows(
            [
                {"promotion_flag": "A", "order_count": 722},
                {"promotion_flag": "B", "order_count": 1738},
                {"promotion_flag": "C", "order_count": 1},
            ],
            expected_wide,
        )
        is False
    )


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


def test_retail_benchmark_v2_110_dataset_integrity():
    path = Path(__file__).resolve().parents[2] / "evals" / "retail_benchmark_v2_110.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["knowledge_base_id"] == "retail_demo"
    cases = data["cases"]
    assert len(cases) == 110

    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))

    cat_counts = Counter(c["category"] for c in cases)
    assert len(cat_counts) == 11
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
        "expect_date_out_of_bounds",
        "expect_partial",
    )
    for case in cases:
        assert case["difficulty"] in {"L1", "L2", "L3"}
        mode_count = sum(1 for k in mode_keys if case.get(k))
        if case.get("expect_partial"):
            assert mode_count in {1, 2}
        else:
            assert mode_count == 1
        if case.get("gold_sql"):
            res = validate_and_rewrite_sql(
                case["gold_sql"],
                dialect="postgres",
                allowed_tables=allowed_tables,
                allowed_schema="dw",
                max_rows=1000,
            )
            assert res.referenced_tables


def test_retail_benchmark_v3_150_dataset_integrity():
    path = Path(__file__).resolve().parents[2] / "evals" / "retail_benchmark_v3_150.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["knowledge_base_id"] == "retail_demo"
    cases = data["cases"]
    assert len(cases) == 150

    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))

    cat_counts = Counter(c["category"] for c in cases)
    assert len(cat_counts) == 15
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
        "expect_date_out_of_bounds",
        "expect_partial",
    )
    for case in cases:
        assert case["difficulty"] in {"L1", "L2", "L3"}
        mode_count = sum(1 for k in mode_keys if case.get(k))
        if case.get("expect_partial"):
            assert mode_count in {1, 2}
        else:
            assert mode_count == 1
        if case.get("gold_sql"):
            res = validate_and_rewrite_sql(
                case["gold_sql"],
                dialect="postgres",
                allowed_tables=allowed_tables,
                allowed_schema="dw",
                max_rows=1000,
            )
            assert res.referenced_tables
