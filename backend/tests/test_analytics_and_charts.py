"""Tests for deterministic time-series, attribution, and ECharts chart builders."""

from collections import defaultdict

from metric_pilot.analytics.attribution import (
    analyze_breakdown,
    analyze_period_attribution,
)
from metric_pilot.analytics.charts import build_chart_spec
from metric_pilot.analytics.time_series import (
    analyze_time_series,
    detect_time_column,
    fill_missing_periods,
)
from metric_pilot.scripts.seed_demo import generate_retail_demo_data


def test_fill_missing_periods_months_and_days():
    month_rows = [
        {"month": "2025-03", "gmv": 300.0},
        {"month": "2025-01", "gmv": 100.0},
    ]
    filled_m, missing_m = fill_missing_periods(month_rows, "month", ["gmv"])
    assert [r["month"] for r in filled_m] == ["2025-01", "2025-02", "2025-03"]
    assert filled_m[1]["gmv"] == 0.0
    assert missing_m == ["2025-02"]

    day_rows = [
        {"day": "2025-05-03", "cnt": 5},
        {"day": "2025-05-01", "cnt": 2},
    ]
    filled_d, missing_d = fill_missing_periods(day_rows, "day", ["cnt"])
    assert [r["day"] for r in filled_d] == ["2025-05-01", "2025-05-02", "2025-05-03"]
    assert missing_d == ["2025-05-02"]


def test_time_series_and_attribution_on_demo_retail_data():
    data = generate_retail_demo_data(seed=202501)
    customers = {c["customer_id"]: c for c in data["dim_customers"]}
    channels = {c["channel_id"]: c for c in data["dim_channels"]}

    monthly_gmv: dict[str, float] = defaultdict(float)
    feb_by_channel: dict[str, float] = defaultdict(float)
    mar_by_channel: dict[str, float] = defaultdict(float)
    region_gmv: dict[str, float] = defaultdict(float)

    for order in data["fact_orders"]:
        ym = order["order_date"][:7]
        monthly_gmv[ym] += order["gmv"]
        reg = customers[order["customer_id"]]["region"]
        region_gmv[reg] += order["gmv"]
        ch_name = channels[order["channel_id"]]["channel_name"]
        if ym == "2025-02":
            feb_by_channel[ch_name] += order["gmv"]
        elif ym == "2025-03":
            mar_by_channel[ch_name] += order["gmv"]

    ts_rows = [{"month": k, "gmv": round(v, 2)} for k, v in monthly_gmv.items()]
    ts_summary = analyze_time_series(ts_rows, "month", ["gmv"])
    assert ts_summary["period_count"] == 12
    assert ts_summary["start_period"] == "2025-01"
    assert ts_summary["end_period"] == "2025-12"

    gmv_stats = ts_summary["metrics"]["gmv"]
    assert gmv_stats["peak"]["period"] in {"2025-06", "2025-11"}
    march_anomalies = [a for a in gmv_stats["anomalies"] if a["period"] == "2025-03"]
    assert len(march_anomalies) == 1
    assert march_anomalies[0]["kind"] == "drop"
    assert march_anomalies[0]["pct_change"] <= -15.0

    attr = analyze_period_attribution(
        [{"channel": k, "gmv": round(v, 2)} for k, v in feb_by_channel.items()],
        [{"channel": k, "gmv": round(v, 2)} for k, v in mar_by_channel.items()],
        "channel",
        "gmv",
    )
    assert attr["total_delta"] < 0
    top_negative_dims = {c["dimension"] for c in attr["contributions"][:2]}
    assert "抖音直播间" in top_negative_dims

    breakdown = analyze_breakdown(
        [{"region": k, "gmv": round(v, 2)} for k, v in region_gmv.items()],
        "region",
        "gmv",
    )
    assert breakdown["top_item"]["dimension"] == "华东"
    assert abs(sum(item["share_pct"] for item in breakdown["items"]) - 100.0) < 0.2


def test_build_chart_spec_variants():
    single = build_chart_spec([{"total": 100}], ["total"], title="汇总")
    assert single.chart_type == "table_only"

    line = build_chart_spec(
        [{"month": "2025-01", "gmv": 100}, {"month": "2025-02", "gmv": 120}],
        ["month", "gmv"],
        title="月度趋势",
    )
    assert line.chart_type == "line"
    assert line.echarts_option["series"][0]["type"] == "line"

    dual = build_chart_spec(
        [
            {"month": "2025-01", "gmv": 100, "orders": 10},
            {"month": "2025-02", "gmv": 120, "orders": 12},
        ],
        ["month", "gmv", "orders"],
        title="双轴趋势",
    )
    assert dual.chart_type == "dual_axis"
    assert len(dual.echarts_option["yAxis"]) == 2

    pie = build_chart_spec(
        [{"region": "华东", "gmv": 60}, {"region": "华北", "gmv": 40}],
        ["region", "gmv"],
        title="大区占比",
        query_hint="查看各大区销售额占比分布",
    )
    assert pie.chart_type == "pie"

    bar = build_chart_spec(
        [{"region": "华东", "gmv": 60}, {"region": "华北", "gmv": 90}],
        ["region", "gmv"],
        title="大区排名",
    )
    assert bar.chart_type == "bar"
    assert bar.echarts_option["xAxis"]["data"][0] == "华北"

    grouped = build_chart_spec(
        [
            {"region": "华东", "gmv": 60, "net": 55},
            {"region": "华北", "gmv": 90, "net": 85},
        ],
        ["region", "gmv", "net"],
        title="多指标对比",
    )
    assert grouped.chart_type == "grouped_bar"
    assert len(grouped.echarts_option["series"]) == 2

    q_rows = [
        {"quarter": "2025-Q1", "gmv": 100, "net_sales": 90},
        {"quarter": "2025-Q2", "gmv": 120, "net_sales": 110},
    ]
    assert detect_time_column(["quarter", "gmv", "net_sales"], q_rows) == "quarter"
    quarterly_dual = build_chart_spec(
        q_rows,
        ["quarter", "gmv", "net_sales"],
        title="季度双轴趋势",
    )
    assert quarterly_dual.chart_type == "dual_axis"
    assert len(quarterly_dual.echarts_option["yAxis"]) == 2
