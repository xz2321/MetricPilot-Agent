"""Specialist Analysis & Visualization agent using deterministic statistics and ECharts."""

from collections.abc import Callable
from typing import Any

from metric_pilot.analytics.attribution import (
    analyze_breakdown,
    analyze_period_attribution,
)
from metric_pilot.analytics.charts import ChartSpec, build_chart_spec
from metric_pilot.analytics.time_series import (
    analyze_time_series,
    detect_numeric_columns,
    detect_time_column,
)


def _noop_writer(_event: dict[str, Any]) -> None:
    return None


def _clean_chart_title(raw: str) -> str:
    """Normalize chart title whitespace without truncating text."""
    return " ".join((raw or "").split()).strip()


def _pick_primary_result(sql_results: list[dict[str, Any]]) -> dict[str, Any] | None:
    for item in sql_results:
        if item.get("rows"):
            return item
    return sql_results[0] if sql_results else None


def run_analysis_and_viz(
    query: str,
    sql_results: list[dict[str, Any]],
    *,
    stream_writer: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run deterministic time-series/breakdown/attribution math and generate an ECharts spec."""
    writer = stream_writer or _noop_writer
    writer(
        {
            "type": "agent_step",
            "agent": "analysis_agent",
            "step": "确定性统计分析与图表生成",
            "status": "running",
        }
    )

    primary = _pick_primary_result(sql_results)
    if not primary or not primary.get("rows"):
        empty_chart = ChartSpec(chart_type="table_only", title=query[:40], echarts_option={})
        writer(
            {
                "type": "agent_step",
                "agent": "analysis_agent",
                "step": "确定性统计分析与图表生成",
                "status": "done",
            }
        )
        return {"analytics_summary": {}, "chart_spec": empty_chart.model_dump()}

    columns: list[str] = list(primary.get("columns") or [])
    rows: list[dict[str, Any]] = list(primary.get("rows") or [])
    if not columns and rows:
        columns = list(rows[0].keys())

    time_col = detect_time_column(columns, rows)
    exclude = {time_col} if time_col else set()
    numeric_cols = detect_numeric_columns(columns, rows, exclude=exclude)

    summary: dict[str, Any] = {}
    if time_col and numeric_cols:
        summary = analyze_time_series(rows, time_col, numeric_cols)
    elif numeric_cols:
        non_numeric = [c for c in columns if c not in numeric_cols]
        if non_numeric:
            summary = analyze_breakdown(rows, non_numeric[0], numeric_cols[0])

    # Compute deterministic period attribution if two comparable categorical results are present
    non_empty_results = [res for res in sql_results if res.get("rows")]
    if len(non_empty_results) >= 2 and not summary.get("kind") == "attribution":
        first_res, second_res = non_empty_results[0], non_empty_results[1]
        c1 = list(first_res.get("columns") or [])
        c2 = list(second_res.get("columns") or [])
        if c1 and c1 == c2 and not detect_time_column(c1, first_res["rows"]):
            nums = detect_numeric_columns(c1, first_res["rows"])
            dims = [c for c in c1 if c not in nums]
            if dims and nums:
                summary["period_attribution"] = analyze_period_attribution(
                    first_res["rows"],
                    second_res["rows"],
                    dims[0],
                    nums[0],
                )

    chart_title = _clean_chart_title(str(primary.get("sub_query") or query))
    chart = build_chart_spec(rows, columns, title=chart_title, query_hint=query)

    if summary:
        writer({"type": "analytics", "summary": summary})
    if chart.chart_type != "table_only":
        writer(
            {
                "type": "chart",
                "chart_type": chart.chart_type,
                "title": chart.title,
                "option": chart.echarts_option,
            }
        )

    writer(
        {
            "type": "agent_step",
            "agent": "analysis_agent",
            "step": "确定性统计分析与图表生成",
            "status": "done",
        }
    )
    return {
        "analytics_summary": summary,
        "chart_spec": chart.model_dump(),
    }
