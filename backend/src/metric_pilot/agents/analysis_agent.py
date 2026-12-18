"""Specialist Analysis & Visualization agent using deterministic statistics and ECharts."""

from collections.abc import Callable
from typing import Any

from metric_pilot.analytics.attribution import (
    analyze_breakdown,
    analyze_period_attribution,
)
from metric_pilot.analytics.charts import (
    ChartSpec,
    build_chart_spec,
    detect_custom_chart_request,
)
from metric_pilot.analytics.dynamic_charts import generate_dynamic_chart_spec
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


def _prepare_analytics_inputs(
    query: str,
    sql_results: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]], str]:
    primary = _pick_primary_result(sql_results)
    if not primary or not primary.get("rows"):
        return {}, [], [], _clean_chart_title(query)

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

    non_empty_results = [res for res in sql_results if res.get("rows")]
    if len(non_empty_results) >= 2 and summary.get("kind") != "attribution":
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
    return summary, columns, rows, chart_title


def _emit_chart_and_summary(
    writer: Callable[[dict[str, Any]], None],
    summary: dict[str, Any],
    chart: ChartSpec,
) -> dict[str, Any]:
    if summary:
        writer({"type": "analytics", "summary": summary})
    if chart.chart_type != "table_only":
        event: dict[str, Any] = {
            "type": "chart",
            "chart_type": chart.chart_type,
            "title": chart.title,
            "option": chart.echarts_option,
        }
        if chart.note:
            event["note"] = chart.note
        if chart.is_dynamic:
            event["is_dynamic"] = True
        writer(event)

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


def _merge_query_hint(raw_query: str, query: str) -> str:
    """Combine original and rewritten queries without duplicating identical strings."""
    raw = (raw_query or "").strip()
    rewritten = (query or "").strip()
    if not raw or raw == rewritten:
        return rewritten
    if not rewritten:
        return raw
    return f"{raw} {rewritten}"


def run_analysis_and_viz(
    query: str,
    sql_results: list[dict[str, Any]],
    *,
    raw_query: str = "",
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

    summary, columns, rows, chart_title = _prepare_analytics_inputs(query, sql_results)
    if not rows:
        empty_chart = ChartSpec(chart_type="table_only", title=chart_title, echarts_option={})
        return _emit_chart_and_summary(writer, {}, empty_chart)

    hint_query = _merge_query_hint(raw_query, query)
    chart = build_chart_spec(
        rows,
        columns,
        title=chart_title,
        query_hint=hint_query,
        period_attribution=summary.get("period_attribution"),
    )
    return _emit_chart_and_summary(writer, summary, chart)


async def run_analysis_and_viz_async(
    query: str,
    sql_results: list[dict[str, Any]],
    *,
    raw_query: str = "",
    llm: Any = None,
    stream_writer: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run deterministic analysis + built-in charts with bounded dynamic LLM chart fallback."""
    writer = stream_writer or _noop_writer
    writer(
        {
            "type": "agent_step",
            "agent": "analysis_agent",
            "step": "确定性统计分析与图表生成",
            "status": "running",
        }
    )

    summary, columns, rows, chart_title = _prepare_analytics_inputs(query, sql_results)
    if not rows:
        empty_chart = ChartSpec(chart_type="table_only", title=chart_title, echarts_option={})
        return _emit_chart_and_summary(writer, {}, empty_chart)

    hint_query = _merge_query_hint(raw_query, query)
    custom_req = detect_custom_chart_request(chart_title, hint_query)
    can_attempt_dynamic = (
        custom_req is not None
        and llm is not None
        and (len(rows) >= 2 or (custom_req[0] == "gauge" and len(rows) >= 1))
    )

    if can_attempt_dynamic and custom_req is not None:
        req_kind, req_label = custom_req
        if req_kind != "map":
            step_title = f"动态生成自定义图表（{req_label}）"
            writer(
                {
                    "type": "agent_step",
                    "agent": "analysis_agent",
                    "step": step_title,
                    "status": "running",
                    "model_tier": "fast",
                }
            )
            dyn_chart, fail_reason = await generate_dynamic_chart_spec(
                llm,
                rows=rows,
                columns=columns,
                title=chart_title,
                query_hint=hint_query,
                requested_kind=req_kind,
                requested_label=req_label,
            )
            if dyn_chart is not None:
                writer(
                    {
                        "type": "agent_step",
                        "agent": "analysis_agent",
                        "step": step_title,
                        "intent": "生成成功",
                        "status": "done",
                        "model_tier": "fast",
                    }
                )
                return _emit_chart_and_summary(writer, summary, dyn_chart)

            writer(
                {
                    "type": "agent_step",
                    "agent": "analysis_agent",
                    "step": step_title,
                    "intent": "已安全降级",
                    "status": "done",
                    "model_tier": "fast",
                }
            )
            fallback_chart = build_chart_spec(
                rows,
                columns,
                title=chart_title,
                query_hint=hint_query,
                period_attribution=summary.get("period_attribution"),
            )
            if fallback_chart.chart_type != "table_only":
                fallback_chart.note = (
                    f"暂无法以「{req_label}」渲染当前数据（{fail_reason}），已自动降级为内置图表展示"
                )
            return _emit_chart_and_summary(writer, summary, fallback_chart)

    chart = build_chart_spec(
        rows,
        columns,
        title=chart_title,
        query_hint=hint_query,
        period_attribution=summary.get("period_attribution"),
    )
    return _emit_chart_and_summary(writer, summary, chart)
