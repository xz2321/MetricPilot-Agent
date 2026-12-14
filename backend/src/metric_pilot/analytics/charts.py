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
        filled_rows, _ = fill_missing_periods(rows, time_col, numeric_cols)
        x_labels = [str(r.get(time_col, "")) for r in filled_rows]
        if len(numeric_cols) == 1:
            m_col = numeric_cols[0]
            y_vals = [round(_to_number(r.get(m_col)) or 0.0, 2) for r in filled_rows]
            option = {
                "title": {"text": title, "left": "left"},
                "tooltip": {"trigger": "axis"},
                "grid": {"left": "4%", "right": "4%", "bottom": "8%", "containLabel": True},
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
            "grid": {"left": "4%", "right": "4%", "bottom": "12%", "containLabel": True},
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
    dim_col = non_numeric[0]

    if len(numeric_cols) == 1:
        m_col = numeric_cols[0]
        pairs = [
            (str(r.get(dim_col) or "未知"), round(_to_number(r.get(m_col)) or 0.0, 2))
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
        option = {
            "title": {"text": title, "left": "left"},
            "tooltip": {"trigger": "axis"},
            "grid": {"left": "4%", "right": "4%", "bottom": "8%", "containLabel": True},
            "xAxis": {"type": "category", "data": [k for k, _ in pairs]},
            "yAxis": {
                "type": "value",
                "name": m_col,
                "nameTextStyle": {"align": "left"},
            },
            "series": [
                {"name": m_col, "type": "bar", "data": [v for _, v in pairs]},
            ],
        }
        return ChartSpec(chart_type="bar", title=title, echarts_option=option)

    selected_metrics = numeric_cols[:3]
    x_labels = [str(r.get(dim_col) or "未知") for r in rows]
    option = {
        "title": {"text": title, "left": "left"},
        "tooltip": {"trigger": "axis"},
        "legend": {"data": selected_metrics, "top": "bottom"},
        "grid": {"left": "4%", "right": "4%", "bottom": "12%", "containLabel": True},
        "xAxis": {"type": "category", "data": x_labels},
        "yAxis": {"type": "value"},
        "series": [
            {
                "name": m_col,
                "type": "bar",
                "data": [round(_to_number(r.get(m_col)) or 0.0, 2) for r in rows],
            }
            for m_col in selected_metrics
        ],
    }
    return ChartSpec(chart_type="grouped_bar", title=title, echarts_option=option)
