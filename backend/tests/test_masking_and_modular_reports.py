"""Tests for multi-scale dual-axis charts, alias-safe masking, sensitive discovery, and modular reports router."""

from metric_pilot.analytics.charts import build_chart_spec
from metric_pilot.api.routers import reports as reports_mod
from metric_pilot.security.data_policy import (
    MaskRule,
    PolicyEnforcedQueryExecutor,
    detect_sensitive_columns,
    mask_value,
)


def test_multiscale_grouped_metrics_auto_dual_axis():
    similar_rows = [
        {"channel": "天猫", "gmv": 90.0, "net_sales": 85.0},
        {"channel": "抖音", "gmv": 70.0, "net_sales": 62.0},
    ]
    similar = build_chart_spec(similar_rows, ["channel", "gmv", "net_sales"], title="渠道对比")
    assert similar.chart_type == "grouped_bar"

    divergent_rows = [
        {"material": "主控芯片", "safety_stock": 2500, "unit_cost": 120.0, "lead_time_days": 7},
        {"material": "电池模组", "safety_stock": 1800, "unit_cost": 85.0, "lead_time_days": 14},
    ]
    divergent = build_chart_spec(
        divergent_rows,
        ["material", "safety_stock", "unit_cost", "lead_time_days"],
        title="物料指标",
    )
    assert divergent.chart_type == "dual_axis"
    assert len(divergent.echarts_option["yAxis"]) == 2
    assert divergent.echarts_option["series"][0]["type"] == "bar"
    assert divergent.echarts_option["series"][1]["type"] == "line"
    assert "量纲差异较大" in divergent.note


def test_new_mask_strategies_and_alias_bypass_protection():
    assert mask_value("6222021001123456789", "bank_card") == "6222 **** **** 6789"
    assert mask_value("12345", "bank_card") == "****"
    assert mask_value("张三丰", "name") == "张*丰"
    assert mask_value("李四", "name") == "李*"
    assert mask_value("王", "name") == "*"

    class FakeInner:
        async def execute(self, sql, *, effective_limit, check_truncation):
            del sql, effective_limit, check_truncation
            return {
                "columns": ["contact", "c", "category"],
                "rows": [
                    {"contact": "13812345678", "c": 185.5, "category": "核心芯片"},
                ],
                "row_count": 1,
                "truncated": False,
            }

    executor = PolicyEnforcedQueryExecutor(
        FakeInner(),
        dialect="postgres",
        mask_rules=[
            MaskRule(table_name="dim_customers", column_name="phone", strategy="phone"),
            MaskRule(table_name="dim_materials", column_name="unit_cost", strategy="redact"),
        ],
    )

    import asyncio

    res = asyncio.run(
        executor.execute(
            "SELECT dc.phone AS contact, COALESCE(dm.unit_cost, 0) AS c, dm.category "
            "FROM dim_customers dc JOIN dim_materials dm ON dc.id = dm.id",
            effective_limit=50,
            check_truncation=False,
        )
    )
    row = res["rows"][0]
    assert row["contact"] == "138****5678"
    assert row["c"] == "***已脱敏***"
    assert row["category"] == "核心芯片"


def test_detect_sensitive_columns_and_existing_protection():
    catalog = {
        "tables": [
            {
                "name": "dim_customers",
                "columns": [
                    {"name": "phone", "description": "客户手机号"},
                    {"name": "email", "description": "邮箱"},
                    {"name": "id_card", "description": "身份证号"},
                    {"name": "bank_card", "description": "银行卡号"},
                    {"name": "customer_name", "description": "客户姓名"},
                    {"name": "region", "description": "所属大区"},
                ],
            },
            {
                "name": "dim_materials",
                "columns": [
                    {"name": "unit_cost", "description": "单位成本"},
                ],
            },
        ]
    }
    suggestions = detect_sensitive_columns(catalog, [("dim_customers", "phone")])
    by_col = {(s["table_name"], s["column_name"]): s for s in suggestions}
    assert by_col[("dim_customers", "phone")]["suggested_strategy"] == "phone"
    assert by_col[("dim_customers", "phone")]["already_protected"] is True
    assert by_col[("dim_customers", "email")]["suggested_strategy"] == "email"
    assert by_col[("dim_customers", "id_card")]["suggested_strategy"] == "id_card"
    assert by_col[("dim_customers", "bank_card")]["suggested_strategy"] == "bank_card"
    assert by_col[("dim_customers", "customer_name")]["suggested_strategy"] == "name"
    assert by_col[("dim_materials", "unit_cost")]["suggested_strategy"] == "redact"
    assert by_col[("dim_materials", "unit_cost")]["already_protected"] is False
    assert ("dim_customers", "region") not in by_col


def test_modular_reports_router_preserves_routes_and_exports():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.state.db_manager = object()
    app.state.settings = object()
    app.include_router(reports_mod.reports_router)
    paths = set(app.openapi()["paths"].keys())
    for expected in (
        "/api/reports/run-sql",
        "/api/reports/explain-sql",
        "/api/reports/assist-sql",
        "/api/reports/export-docx",
        "/api/reports/export-pptx",
        "/api/reports/export-xlsx",
        "/api/reports/{report_id}",
    ):
        assert expected in paths

    client = TestClient(app)
    resp = client.post("/api/reports/run-sql", json={"knowledge_base_id": "kb", "sql": "SELECT 1"})
    # Must reach auth check on /run-sql rather than 404/405 shadowing by /{report_id}
    assert resp.status_code == 401
    assert callable(reports_mod.run_custom_sql)
    assert callable(reports_mod.parse_explain_diagnostics)
    assert callable(reports_mod._unescape_llm_text)
