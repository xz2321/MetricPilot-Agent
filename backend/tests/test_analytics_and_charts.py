"""Tests for deterministic time-series, attribution, and ECharts chart builders."""

from collections import defaultdict

from metric_pilot.agents.analysis_agent import _clean_chart_title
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


def test_build_chart_spec_time_dimension_pivot():
    months = ["2025-02", "2025-03", "2025-04"]
    channels = ["抖音直播间", "天猫旗舰店", "京东自营旗舰店", "微信小程序", "城市旗舰店", "区域加盟店"]
    rows = [
        {
            "channel_name": ch,
            "month": m,
            "gmv": 10000.0 + idx * 500 + m_idx * 200,
            "order_count": 20 + idx,
        }
        for m_idx, m in enumerate(months)
        for idx, ch in enumerate(channels)
    ]
    spec = build_chart_spec(
        rows,
        ["channel_name", "month", "gmv", "order_count"],
        title="2025年3月业绩洼地：渠道月度贡献对比",
    )
    assert spec.chart_type == "grouped_bar"
    assert spec.echarts_option["xAxis"]["data"] == months
    assert len(spec.echarts_option["series"]) == 6
    assert {s["name"] for s in spec.echarts_option["series"]} == set(channels)


def test_build_chart_spec_multidim_top10_and_dual_axis():
    rows = [
        {
            "channel_name": f"渠道{i // 4 + 1}",
            "category": f"品类{i % 4 + 1}",
            "order_count": 15 + i,
            "gmv": 12000.0 - i * 300,
            "refund_amount": 3000.0 - i * 100,
            "refund_rate": round(40.0 - i * 1.2, 2),
        }
        for i in range(23)
    ]
    spec = build_chart_spec(
        rows,
        ["channel_name", "category", "order_count", "gmv", "refund_amount", "refund_rate"],
        title="2025年3月退款率异常：渠道×品类下钻",
    )
    assert spec.chart_type == "dual_axis"
    assert len(spec.echarts_option["xAxis"]["data"]) == 10
    assert " · " in spec.echarts_option["xAxis"]["data"][0]
    assert [s["name"] for s in spec.echarts_option["series"]] == [
        "refund_amount",
        "refund_rate",
    ]
    assert "前 10 项" in spec.echarts_option["title"]["subtext"]


def test_build_chart_spec_single_metric_top10_cap():
    rows = [{"sku_name": f"商品{i}", "gmv": 5000.0 - i * 100} for i in range(15)]
    spec = build_chart_spec(rows, ["sku_name", "gmv"], title="商品GMV排行")
    assert spec.chart_type == "bar"
    assert len(spec.echarts_option["xAxis"]["data"]) == 10
    assert "前 10 项" in spec.echarts_option["title"]["subtext"]


def test_clean_chart_title_preserves_full_text_without_ellipsis():
    long_query = "按销售渠道×商品品类统计2025年GMV、净销售额、毛利额、毛利率、退款率和订单数，识别各渠道的贡献差异"
    cleaned = _clean_chart_title(f"  {long_query}  ")
    assert cleaned == long_query
    assert "…" not in cleaned


def test_chart_metric_focus_avoids_refund_hijack_and_sorts_top10():
    # Margin-focused card that mentions refund_rate in column list should still pick gross_profit + gross_margin
    margin_rows = [
        {
            "category": f"品类{i}",
            "region": "华东",
            "gmv": 20000.0 + i * 100,
            "gross_profit": 10000.0 + i * 500,
            "gross_margin": 52.0 + i * 0.3,
            "refund_rate_pct": 2.1,
        }
        for i in range(12)
    ]
    margin_spec = build_chart_spec(
        margin_rows,
        ["category", "region", "gmv", "gross_profit", "gross_margin", "refund_rate_pct"],
        title="按商品品类、会员等级统计2025年GMV、毛利额、毛利率和退款率",
        query_hint="请基于「高毛利品类×会员区域交叉渗透机会」继续深入下钻",
    )
    assert margin_spec.chart_type == "dual_axis"
    assert [s["name"] for s in margin_spec.echarts_option["series"]] == [
        "gross_profit",
        "gross_margin",
    ]

    # General multi-period channel comparison mentioning refund_rate should pick GMV instead of refund_rate
    months = ["2025-02", "2025-03", "2025-04"]
    channels = ["抖音直播间", "天猫旗舰店"]
    pivot_rows = [
        {
            "channel_name": ch,
            "month": m,
            "gmv": 30000.0 if ch == "抖音直播间" else 25000.0,
            "refund_rate_pct": 12.5,
        }
        for m in months
        for ch in channels
    ]
    pivot_spec = build_chart_spec(
        pivot_rows,
        ["channel_name", "month", "gmv", "refund_rate_pct"],
        title="查询2025年2-4月各销售渠道月度GMV、毛利率、退款率",
        query_hint="请基于「2025年3月业绩洼地：渠道月度贡献对比」继续深入下钻",
    )
    assert pivot_spec.chart_type == "grouped_bar"
    assert pivot_spec.echarts_option["yAxis"]["name"] == "gmv"

    # Unsorted 24 rows should sort descending by GMV before slicing Top 10
    unsorted_rows = [
        {
            "channel_name": f"渠道{i // 4}",
            "category": f"品类{i % 4}",
            "gmv": float((i * 7) % 24) * 1000.0,
            "refund_rate_pct": 3.0,
        }
        for i in range(24)
    ]
    top_spec = build_chart_spec(
        unsorted_rows,
        ["channel_name", "category", "gmv", "refund_rate_pct"],
        title="按销售渠道×商品品类统计2025年GMV和退款率",
    )
    top_gmv = top_spec.echarts_option["series"][0]["data"]
    assert len(top_gmv) == 10
    assert top_gmv[0] == 23000.0
    assert top_gmv == sorted(top_gmv, reverse=True)
