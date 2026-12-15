"""Automatic ECharts specification builder from tabular query results."""

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from metric_pilot.analytics.time_series import (
    _to_number,
    detect_numeric_columns,
    detect_time_column,
    fill_missing_periods,
)

_SHARE_HINT_RE = re.compile(r"(占比|分布|比例|构成|份额|share|ratio)", re.IGNORECASE)
_RATE_COL_RE = re.compile(r"(rate|ratio|margin|pct|percent|率|占比|比例)", re.IGNORECASE)
_MAX_CATEGORY_ITEMS = 10
_MAX_SERIES_COUNT = 8


def _format_dim_label(row: dict[str, Any], dim_cols: list[str]) -> str:
    """Join up to 3 non-numeric dimension values into a compact category label."""
    parts = [str(row.get(c) or "").strip() for c in dim_cols[:3]]
    parts = [p for p in parts if p]
    return " · ".join(parts) if parts else "未知"


def _axis_label_style(labels: list[str]) -> dict[str, Any]:
    """Rotate dense or long X-axis labels without truncating text."""
    max_len = max((len(lbl) for lbl in labels), default=0)
    if len(labels) >= 6 or max_len >= 8:
        return {
            "interval": 0,
            "rotate": 22,
            "fontSize": 11,
        }
    return {}


def _detect_metric_focus(title: str, query_hint: str) -> Literal["refund", "margin", "general"]:
    """Infer whether chart focus is refund, margin, or general revenue metrics."""
    head = f"{title[:22]} {query_hint[:28]}".lower()
    full = f"{title} {query_hint}".lower()
    has_gmv = any(k in full for k in ("gmv", "成交", "销售", "营收", "业绩", "revenue", "sales"))
    has_margin = any(k in full for k in ("毛利", "利润", "margin", "profit"))
    has_refund = any(k in full for k in ("退款", "退货", "refund"))

    if any(k in head for k in ("退款", "退货", "refund")) or (
        has_refund and not (has_gmv and has_margin)
    ):
        return "refund"
    if any(k in head for k in ("毛利", "利润", "margin", "profit")) or (
        has_margin and not has_gmv
    ):
        return "margin"
    return "general"


def _pick_amount_and_rate_cols(
    numeric_cols: list[str],
    title: str,
    query_hint: str,
) -> tuple[str | None, str | None]:
    """Pick the best paired (amount, rate) metrics when mixed scales exist."""
    rate_cols = [c for c in numeric_cols if _RATE_COL_RE.search(c)]
    non_rate_cols = [c for c in numeric_cols if c not in rate_cols]
    if not rate_cols or not non_rate_cols:
        return None, None

    focus = _detect_metric_focus(title, query_hint)
    rate_col = rate_cols[0]
    if focus == "refund":
        rate_col = next(
            (c for c in rate_cols if any(k in c.lower() for k in ("refund", "退款"))),
            rate_col,
        )
    elif focus == "margin":
        rate_col = next(
            (c for c in rate_cols if any(k in c.lower() for k in ("margin", "毛利"))),
            rate_col,
        )
    else:
        rate_col = next(
            (c for c in rate_cols if any(k in c.lower() for k in ("margin", "毛利"))),
            rate_col,
        )

    amount_col = non_rate_cols[0]
    if focus == "refund":
        amount_col = next(
            (c for c in non_rate_cols if any(k in c.lower() for k in ("refund", "退款"))),
            amount_col,
        )
    elif focus == "margin":
        amount_col = next(
            (c for c in non_rate_cols if any(k in c.lower() for k in ("profit", "毛利"))),
            amount_col,
        )
    else:
        for preferred in ("gmv", "net_sales", "gross_profit", "sales", "revenue", "amount"):
            match = next((c for c in non_rate_cols if preferred in c.lower()), None)
            if match:
                amount_col = match
                break

    return amount_col, rate_col


def _pick_primary_metric(numeric_cols: list[str], title: str, query_hint: str) -> str:
    """Pick a primary numeric column for multi-series time + dimension charts."""
    focus = _detect_metric_focus(title, query_hint)
    if focus == "refund":
        match = next(
            (c for c in numeric_cols if any(k in c.lower() for k in ("refund", "退款"))),
            None,
        )
        if match:
            return match
    elif focus == "margin":
        match = next(
            (c for c in numeric_cols if any(k in c.lower() for k in ("profit", "margin", "毛利"))),
            None,
        )
        if match:
            return match
    for preferred in ("gmv", "net_sales", "gross_profit", "sales", "revenue", "amount"):
        match = next((c for c in numeric_cols if preferred in c.lower()), None)
        if match:
            return match
    return numeric_cols[0]


class ChartSpec(BaseModel):
    """Structured chart specification ready for frontend ECharts rendering."""

    chart_type: Literal["line", "bar", "dual_axis", "pie", "grouped_bar", "table_only"]
    title: str
    echarts_option: dict[str, Any] = Field(default_factory=dict)


def build_chart_spec(
    rows: list[dict[str, Any]],
    columns: list[str],
    *,
    title: str,
    query_hint: str = "",
) -> ChartSpec:
    """Choose the best chart type and generate a complete ECharts option dictionary."""
    if len(rows) <= 1 or not columns:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    time_col = detect_time_column(columns, rows)
    exclude = {time_col} if time_col else set()
    numeric_cols = detect_numeric_columns(columns, rows, exclude=exclude)
    if not numeric_cols:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    if time_col:
        series_dims = [c for c in columns if c != time_col and c not in numeric_cols]
        unique_periods = sorted(
            {str(r.get(time_col, "")) for r in rows if str(r.get(time_col, "")).strip()}
        )
        if series_dims and len(unique_periods) >= 2 and len(rows) > len(unique_periods):
            primary_metric = _pick_primary_metric(numeric_cols, title, query_hint)
            pivot: dict[str, dict[str, float]] = {}
            for r in rows:
                s_label = _format_dim_label(r, series_dims)
                p_label = str(r.get(time_col, "")).strip()
                if not p_label:
                    continue
                val = _to_number(r.get(primary_metric))
                if val is not None:
                    pivot.setdefault(s_label, {})[p_label] = (
                        pivot.get(s_label, {}).get(p_label, 0.0) + val
                    )

            if pivot:
                ranked_series = sorted(
                    pivot.keys(),
                    key=lambda name: sum(pivot[name].values()),
                    reverse=True,
                )
                top_series = ranked_series[:_MAX_SERIES_COUNT]
                series_type: Literal["bar", "line"] = (
                    "bar" if len(unique_periods) <= 4 else "line"
                )
                chart_type: Literal["grouped_bar", "line"] = (
                    "grouped_bar" if series_type == "bar" else "line"
                )
                title_obj: dict[str, Any] = {"text": title, "left": "left"}
                if len(pivot) > _MAX_SERIES_COUNT:
                    title_obj["subtext"] = (
                        f"展示前 {_MAX_SERIES_COUNT} 个系列（共 {len(pivot)} 个）"
                    )
                option = {
                    "title": title_obj,
                    "tooltip": {"trigger": "axis"},
                    "legend": {"type": "scroll", "data": top_series, "top": "bottom"},
                    "grid": {
                        "left": "4%",
                        "right": "4%",
                        "top": 86 if "subtext" in title_obj else 66,
                        "bottom": 52,
                        "containLabel": True,
                    },
                    "xAxis": {
                        "type": "category",
                        "data": unique_periods,
                        **({"boundaryGap": False} if series_type == "line" else {}),
                    },
                    "yAxis": {
                        "type": "value",
                        "name": primary_metric,
                        "nameTextStyle": {"align": "left"},
                    },
                    "series": [
                        {
                            "name": s_name,
                            "type": series_type,
                            **(
                                {"smooth": True}
                                if series_type == "line"
                                else {"barMaxWidth": 28}
                            ),
                            "data": [
                                round(pivot[s_name].get(p, 0.0), 2) for p in unique_periods
                            ],
                        }
                        for s_name in top_series
                    ],
                }
                return ChartSpec(chart_type=chart_type, title=title, echarts_option=option)

        filled_rows, _ = fill_missing_periods(rows, time_col, numeric_cols)
        x_labels = [str(r.get(time_col, "")) for r in filled_rows]
        if len(numeric_cols) == 1:
            m_col = numeric_cols[0]
            y_vals = [round(_to_number(r.get(m_col)) or 0.0, 2) for r in filled_rows]
            option = {
                "title": {"text": title, "left": "left"},
                "tooltip": {"trigger": "axis"},
                "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 44, "containLabel": True},
                "xAxis": {"type": "category", "data": x_labels, "boundaryGap": False},
                "yAxis": {
                    "type": "value",
                    "name": m_col,
                    "nameTextStyle": {"align": "left"},
                },
                "series": [
                    {
                        "name": m_col,
                        "type": "line",
                        "smooth": True,
                        "areaStyle": {"opacity": 0.14},
                        "data": y_vals,
                    }
                ],
            }
            return ChartSpec(chart_type="line", title=title, echarts_option=option)

        m1, m2 = numeric_cols[0], numeric_cols[1]
        y1 = [round(_to_number(r.get(m1)) or 0.0, 2) for r in filled_rows]
        y2 = [round(_to_number(r.get(m2)) or 0.0, 2) for r in filled_rows]
        option = {
            "title": {"text": title, "left": "left"},
            "tooltip": {"trigger": "axis"},
            "legend": {"data": [m1, m2], "top": "bottom"},
            "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 52, "containLabel": True},
            "xAxis": {"type": "category", "data": x_labels},
            "yAxis": [
                {
                    "type": "value",
                    "name": m1,
                    "nameTextStyle": {"align": "left"},
                },
                {
                    "type": "value",
                    "name": m2,
                    "nameTextStyle": {"align": "right"},
                },
            ],
            "series": [
                {"name": m1, "type": "bar", "yAxisIndex": 0, "data": y1},
                {"name": m2, "type": "line", "smooth": True, "yAxisIndex": 1, "data": y2},
            ],
        }
        return ChartSpec(chart_type="dual_axis", title=title, echarts_option=option)

    non_numeric = [c for c in columns if c not in numeric_cols]
    if not non_numeric:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    if len(numeric_cols) == 1:
        m_col = numeric_cols[0]
        pairs = [
            (_format_dim_label(r, non_numeric), round(_to_number(r.get(m_col)) or 0.0, 2))
            for r in rows
        ]
        if (
            2 <= len(pairs) <= 7
            and all(val >= 0 for _, val in pairs)
            and _SHARE_HINT_RE.search(query_hint)
        ):
            option = {
                "title": {"text": title, "left": "center"},
                "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                "legend": {"orient": "horizontal", "bottom": "0%"},
                "series": [
                    {
                        "name": m_col,
                        "type": "pie",
                        "radius": ["42%", "70%"],
                        "data": [{"name": k, "value": v} for k, v in pairs],
                    }
                ],
            }
            return ChartSpec(chart_type="pie", title=title, echarts_option=option)

        pairs.sort(key=lambda item: item[1], reverse=True)
        total_count = len(pairs)
        top_pairs = pairs[:_MAX_CATEGORY_ITEMS]
        x_labels = [k for k, _ in top_pairs]
        title_obj = {"text": title, "left": "left"}
        if total_count > _MAX_CATEGORY_ITEMS:
            title_obj["subtext"] = (
                f"展示前 {_MAX_CATEGORY_ITEMS} 项（共 {total_count} 项，完整数据见明细）"
            )
        axis_label = _axis_label_style(x_labels)
        option = {
            "title": title_obj,
            "tooltip": {"trigger": "axis"},
            "grid": {
                "left": "4%",
                "right": "4%",
                "top": 86 if "subtext" in title_obj else 66,
                "bottom": 44,
                "containLabel": True,
            },
            "xAxis": {
                "type": "category",
                "data": x_labels,
                **({"axisLabel": axis_label} if axis_label else {}),
            },
            "yAxis": {
                "type": "value",
                "name": m_col,
                "nameTextStyle": {"align": "left"},
            },
            "series": [
                {"name": m_col, "type": "bar", "barMaxWidth": 36, "data": [v for _, v in top_pairs]},
            ],
        }
        return ChartSpec(chart_type="bar", title=title, echarts_option=option)

    total_count = len(rows)
    amount_col, rate_col = _pick_amount_and_rate_cols(numeric_cols, title, query_hint)
    sort_col = amount_col or _pick_primary_metric(numeric_cols, title, query_hint)
    if total_count > _MAX_CATEGORY_ITEMS:
        sorted_rows = sorted(
            rows,
            key=lambda r: _to_number(r.get(sort_col)) or 0.0,
            reverse=True,
        )
        plot_rows = sorted_rows[:_MAX_CATEGORY_ITEMS]
    else:
        plot_rows = rows
    x_labels = [_format_dim_label(r, non_numeric) for r in plot_rows]
    axis_label = _axis_label_style(x_labels)
    title_obj = {"text": title, "left": "left"}
    if total_count > _MAX_CATEGORY_ITEMS:
        title_obj["subtext"] = (
            f"展示前 {_MAX_CATEGORY_ITEMS} 项（共 {total_count} 项，完整数据见明细）"
        )

    if amount_col and rate_col:
        y_amt = [round(_to_number(r.get(amount_col)) or 0.0, 2) for r in plot_rows]
        y_rate = [round(_to_number(r.get(rate_col)) or 0.0, 2) for r in plot_rows]
        option = {
            "title": title_obj,
            "tooltip": {"trigger": "axis"},
            "legend": {"data": [amount_col, rate_col], "top": "bottom"},
            "grid": {
                "left": "4%",
                "right": "4%",
                "top": 86 if "subtext" in title_obj else 66,
                "bottom": 52,
                "containLabel": True,
            },
            "xAxis": {
                "type": "category",
                "data": x_labels,
                **({"axisLabel": axis_label} if axis_label else {}),
            },
            "yAxis": [
                {
                    "type": "value",
                    "name": amount_col,
                    "nameTextStyle": {"align": "left"},
                },
                {
                    "type": "value",
                    "name": rate_col,
                    "nameTextStyle": {"align": "right"},
                },
            ],
            "series": [
                {
                    "name": amount_col,
                    "type": "bar",
                    "barMaxWidth": 32,
                    "yAxisIndex": 0,
                    "data": y_amt,
                },
                {
                    "name": rate_col,
                    "type": "line",
                    "smooth": True,
                    "yAxisIndex": 1,
                    "data": y_rate,
                },
            ],
        }
        return ChartSpec(chart_type="dual_axis", title=title, echarts_option=option)

    selected_metrics = numeric_cols[:3]
    option = {
        "title": title_obj,
        "tooltip": {"trigger": "axis"},
        "legend": {"data": selected_metrics, "top": "bottom"},
        "grid": {
            "left": "4%",
            "right": "4%",
            "top": 86 if "subtext" in title_obj else 66,
            "bottom": 52,
            "containLabel": True,
        },
        "xAxis": {
            "type": "category",
            "data": x_labels,
            **({"axisLabel": axis_label} if axis_label else {}),
        },
        "yAxis": {"type": "value"},
        "series": [
            {
                "name": m_col,
                "type": "bar",
                "barMaxWidth": 28,
                "data": [round(_to_number(r.get(m_col)) or 0.0, 2) for r in plot_rows],
            }
            for m_col in selected_metrics
        ],
    }
    return ChartSpec(chart_type="grouped_bar", title=title, echarts_option=option)
