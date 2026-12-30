"""Automatic ECharts specification builder from tabular query results."""

import re
import statistics
from typing import Any, Literal

from pydantic import BaseModel, Field

from metric_pilot.analytics.time_series import (
    _to_number,
    detect_numeric_columns,
    detect_time_column,
    fill_missing_periods,
    period_sort_key,
)


def _format_axis_name(cols: list[str]) -> str:
    cleaned = [c.strip() for c in cols if c and c.strip()]
    return " · ".join(cleaned[:3])

ChartType = Literal[
    "line",
    "bar",
    "horizontal_bar",
    "pareto",
    "dual_axis",
    "pie",
    "grouped_bar",
    "stacked_bar",
    "stacked_area",
    "heatmap",
    "scatter",
    "funnel",
    "waterfall",
    "dynamic",
    "table_only",
]

_SHARE_HINT_RE = re.compile(r"(占比|分布|比例|构成|份额|share|ratio)", re.IGNORECASE)
_RATE_COL_RE = re.compile(r"(rate|ratio|margin|pct|percent|率|占比|比例)", re.IGNORECASE)
_FUNNEL_COL_RE = re.compile(r"(stage|step|环节|阶段|漏斗)", re.IGNORECASE)
_FUNNEL_HINT_RE = re.compile(r"(转化|漏斗|流失|funnel)", re.IGNORECASE)
_FUNNEL_STAGE_KEYWORDS = (
    "曝光",
    "浏览",
    "访问",
    "点击",
    "加购",
    "收藏",
    "下单",
    "提交",
    "支付",
    "付款",
    "成交",
    "完成",
    "复购",
)

_CHART_INTENT_PATTERNS: list[tuple[ChartType, re.Pattern[str]]] = [
    ("heatmap", re.compile(r"(热力图|矩阵图|色阶图|heatmap)", re.IGNORECASE)),
    ("funnel", re.compile(r"(漏斗图|转化漏斗|漏斗|funnel)", re.IGNORECASE)),
    ("scatter", re.compile(r"(散点图|气泡图|四象限|象限图|波士顿|相关性|scatter|bubble|quadrant)", re.IGNORECASE)),
    ("waterfall", re.compile(r"(瀑布图|归因桥|桥图|增减拆解|waterfall|bridge)", re.IGNORECASE)),
    ("stacked_area", re.compile(r"(堆叠面积|面积堆叠|堆积面积|stacked\s*area)", re.IGNORECASE)),
    ("stacked_bar", re.compile(r"(堆叠柱|堆叠图|堆积柱|构成趋势|stacked\s*bar)", re.IGNORECASE)),
    ("pareto", re.compile(r"(帕累托|二八|80/20|累计占比|pareto)", re.IGNORECASE)),
    ("horizontal_bar", re.compile(r"(横向柱|条形图|横条图|水平柱|horizontal)", re.IGNORECASE)),
    ("pie", re.compile(r"(饼图|环形图|pie)", re.IGNORECASE)),
    ("line", re.compile(r"(折线图|曲线图|line)", re.IGNORECASE)),
    ("bar", re.compile(r"(柱状图|\bbar\b)", re.IGNORECASE)),
]
_MAX_CATEGORY_ITEMS = 10
_MAX_SERIES_COUNT = 8


_CUSTOM_CHART_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("map", "地理地图", re.compile(r"(中国地图|世界地图|地理地图|省份地图|区域地图|地图|\bgeo\b|\bmap\b)", re.IGNORECASE)),
    ("radar", "雷达图", re.compile(r"(雷达图|蛛网图|能力图|\bradar\b)", re.IGNORECASE)),
    ("sankey", "桑基图", re.compile(r"(桑基图|流向图|流量流向|\bsankey\b)", re.IGNORECASE)),
    ("sunburst", "旭日图", re.compile(r"(旭日图|多层环形|\bsunburst\b)", re.IGNORECASE)),
    ("treemap", "矩形树图", re.compile(r"(矩形树图|树图|\btreemap\b)", re.IGNORECASE)),
    ("rose", "南丁格尔玫瑰图", re.compile(r"(玫瑰图|南丁格尔|\brose\b)", re.IGNORECASE)),
    ("boxplot", "箱线图", re.compile(r"(箱线图|盒须图|\bboxplot\b)", re.IGNORECASE)),
    ("polar", "极坐标图", re.compile(r"(极坐标|玉玦图|\bpolar\b)", re.IGNORECASE)),
    ("gauge", "仪表盘", re.compile(r"(仪表盘|进度盘|\bgauge\b)", re.IGNORECASE)),
]


def detect_custom_chart_request(title: str, query_hint: str) -> tuple[str, str] | None:
    """Detect chart types not covered by built-in templates (triggers dynamic LLM fallback)."""
    combined = f"{query_hint} {title}".strip()
    if not combined:
        return None
    for kind, label, pattern in _CUSTOM_CHART_PATTERNS:
        if pattern.search(combined):
            return kind, label
    return None


class ChartSpec(BaseModel):
    """Structured chart specification ready for frontend ECharts rendering."""

    chart_type: ChartType
    title: str
    echarts_option: dict[str, Any] = Field(default_factory=dict)
    note: str = ""
    is_dynamic: bool = False


def _format_dim_label(row: dict[str, Any], dim_cols: list[str]) -> str:
    """Join up to 3 non-numeric dimension values into a compact category label."""
    parts = [str(row.get(c) or "").strip() for c in dim_cols[:3]]
    parts = [p for p in parts if p]
    return " · ".join(parts) if parts else "未知"


def _axis_label_style(labels: list[str]) -> dict[str, Any]:
    """Rotate dense or long X-axis labels cleanly while preventing overlap."""
    max_len = max((len(lbl) for lbl in labels), default=0)
    if len(labels) >= 6 or max_len >= 8:
        style: dict[str, Any] = {
            "rotate": 38,
            "fontSize": 11,
            "hideOverlap": True,
            "margin": 10,
        }
        if len(labels) <= 10:
            style["interval"] = 0
        return style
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


def _detect_requested_chart(title: str, query_hint: str) -> ChartType | None:
    """Detect whether the user or card title explicitly asks for a specific chart type."""
    combined = f"{query_hint} {title}".strip()
    if not combined:
        return None
    for chart_type, pattern in _CHART_INTENT_PATTERNS:
        if pattern.search(combined):
            return chart_type
    return None


def _build_heatmap_spec(
    rows: list[dict[str, Any]],
    x_col: str,
    y_col: str,
    val_col: str,
    title: str,
    *,
    is_time_x: bool = False,
) -> ChartSpec:
    is_rate = bool(_RATE_COL_RE.search(val_col))
    agg: dict[tuple[str, str], list[float]] = {}
    x_totals: dict[str, float] = {}
    y_totals: dict[str, float] = {}

    for r in rows:
        xv = str(r.get(x_col) or "未知").strip() or "未知"
        yv = str(r.get(y_col) or "未知").strip() or "未知"
        num = _to_number(r.get(val_col))
        if num is None:
            continue
        agg.setdefault((xv, yv), []).append(num)
        x_totals[xv] = x_totals.get(xv, 0.0) + num
        y_totals[yv] = y_totals.get(yv, 0.0) + num

    if not agg:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    x_vals = (
        sorted(x_totals.keys(), key=period_sort_key)[:12]
        if is_time_x
        else [k for k, _ in sorted(x_totals.items(), key=lambda kv: kv[1], reverse=True)[:12]]
    )
    y_vals = [k for k, _ in sorted(y_totals.items(), key=lambda kv: kv[1], reverse=True)[:12]]

    x_idx_map = {k: i for i, k in enumerate(x_vals)}
    y_idx_map = {k: i for i, k in enumerate(y_vals)}

    data_pts: list[list[Any]] = []
    values_only: list[float] = []
    for (xv, yv), nums in agg.items():
        if xv not in x_idx_map or yv not in y_idx_map:
            continue
        val = round(sum(nums) / len(nums), 2) if is_rate else round(sum(nums), 2)
        data_pts.append([x_idx_map[xv], y_idx_map[yv], val])
        values_only.append(val)

    if not data_pts:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    vmin = min(values_only)
    vmax = max(values_only)
    if vmax <= vmin:
        vmax = vmin + 1.0

    warm_palette = ["#fff7ed", "#fdba74", "#ea580c", "#b91c1c"]
    cool_palette = ["#eef2ff", "#818cf8", "#4f46e5", "#312e81"]
    palette = warm_palette if any(k in val_col.lower() for k in ("refund", "退款")) else cool_palette

    option = {
        "title": {"text": title, "left": "left"},
        "tooltip": {"position": "top"},
        "grid": {"left": "4%", "right": "4%", "top": 48, "bottom": 62, "containLabel": True},
        "xAxis": {
            "type": "category",
            "name": x_col,
            "data": x_vals,
            "splitArea": {"show": True},
            "axisLabel": _axis_label_style(x_vals),
        },
        "yAxis": {
            "type": "category",
            "data": y_vals,
            "splitArea": {"show": True},
        },
        "visualMap": {
            "min": round(vmin, 2),
            "max": round(vmax, 2),
            "calculable": True,
            "orient": "horizontal",
            "left": "center",
            "bottom": 0,
            "inRange": {"color": palette},
        },
        "series": [
            {
                "name": val_col,
                "type": "heatmap",
                "data": data_pts,
                "label": {"show": len(x_vals) * len(y_vals) <= 64},
                "emphasis": {"itemStyle": {"shadowBlur": 10, "shadowColor": "rgba(0,0,0,0.25)"}},
            }
        ],
    }
    return ChartSpec(chart_type="heatmap", title=title, echarts_option=option)


def _build_scatter_spec(
    rows: list[dict[str, Any]],
    dim_cols: list[str],
    x_col: str,
    y_col: str,
    size_col: str | None,
    title: str,
) -> ChartSpec:
    plot_rows = rows[:40]
    points: list[dict[str, Any]] = []
    xs: list[float] = []
    ys: list[float] = []
    sizes: list[float] = []

    for r in plot_rows:
        xv = _to_number(r.get(x_col))
        yv = _to_number(r.get(y_col))
        if xv is None or yv is None:
            continue
        sv = (_to_number(r.get(size_col)) or 0.0) if size_col else 1.0
        xs.append(round(xv, 2))
        ys.append(round(yv, 2))
        sizes.append(max(sv, 0.0))
        label = _format_dim_label(r, dim_cols) if dim_cols else f"({xv:.2f}, {yv:.2f})"
        points.append({"name": label, "value": [round(xv, 2), round(yv, 2), round(sv, 2)]})

    if len(points) < 2:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    if size_col and sizes and max(sizes) > min(sizes):
        s_min, s_max = min(sizes), max(sizes)
        for pt, sv in zip(points, sizes, strict=False):
            pt["symbolSize"] = round(10 + (sv - s_min) / (s_max - s_min) * 24, 1)
    else:
        for pt in points:
            pt["symbolSize"] = 14

    x_med = round(statistics.median(xs), 2)
    y_med = round(statistics.median(ys), 2)

    title_obj: dict[str, Any] = {"text": title, "left": "left"}
    if len(rows) > 40:
        title_obj["subtext"] = f"展示前 40 项（共 {len(rows)} 项，虚线为中位数四象限分割）"
    else:
        title_obj["subtext"] = f"虚线为中位数象限线（{x_col}={x_med}，{y_col}={y_med}）"

    option = {
        "title": title_obj,
        "tooltip": {"trigger": "item"},
        "grid": {"left": "4%", "right": "6%", "top": 86, "bottom": 44, "containLabel": True},
        "xAxis": {
            "type": "value",
            "name": x_col,
            "nameLocation": "middle",
            "nameGap": 26,
            "splitLine": {"lineStyle": {"type": "dashed"}},
        },
        "yAxis": {
            "type": "value",
            "name": y_col,
            "nameTextStyle": {"align": "left"},
            "splitLine": {"lineStyle": {"type": "dashed"}},
        },
        "series": [
            {
                "name": f"{x_col} vs {y_col}",
                "type": "scatter",
                "data": points,
                "label": {
                    "show": len(points) <= 18,
                    "position": "top",
                    "formatter": "{b}",
                    "fontSize": 10,
                },
                "markLine": {
                    "silent": True,
                    "lineStyle": {"type": "dashed", "color": "#94a3b8"},
                    "data": [
                        {"xAxis": x_med, "name": f"{x_col}中位数"},
                        {"yAxis": y_med, "name": f"{y_col}中位数"},
                    ],
                },
            }
        ],
    }
    return ChartSpec(chart_type="scatter", title=title, echarts_option=option)


def _stage_rank(label: str) -> int | None:
    for idx, kw in enumerate(_FUNNEL_STAGE_KEYWORDS):
        if kw in label:
            return idx
    return None


def _build_funnel_spec(
    rows: list[dict[str, Any]],
    dim_cols: list[str],
    val_col: str,
    title: str,
) -> ChartSpec:
    agg: dict[str, float] = {}
    for r in rows:
        lbl = _format_dim_label(r, dim_cols) if dim_cols else "阶段"
        num = _to_number(r.get(val_col))
        if num is None or num < 0:
            continue
        agg[lbl] = round(agg.get(lbl, 0.0) + num, 2)

    pairs = list(agg.items())
    if len(pairs) < 2:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    stage_matches = [(_stage_rank(lbl), lbl, val) for lbl, val in pairs]
    if all(rank is not None for rank, _, _ in stage_matches):
        stage_matches.sort(key=lambda item: item[0] or 0)
        ordered = [(lbl, val) for _, lbl, val in stage_matches[:10]]
    else:
        pairs.sort(key=lambda item: item[1], reverse=True)
        ordered = pairs[:10]

    option = {
        "title": {"text": title, "left": "center"},
        "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
        "legend": {"type": "scroll", "orient": "horizontal", "bottom": 0},
        "series": [
            {
                "name": val_col,
                "type": "funnel",
                "left": "12%",
                "top": 56,
                "bottom": 44,
                "width": "76%",
                "sort": "none",
                "gap": 2,
                "label": {"show": True, "position": "inside", "formatter": "{b}: {c}"},
                "data": [{"name": lbl, "value": val} for lbl, val in ordered],
            }
        ],
    }
    return ChartSpec(chart_type="funnel", title=title, echarts_option=option)


def _build_waterfall_spec(
    items: list[tuple[str, float]],
    title: str,
    metric_name: str,
    *,
    start_label: str | None = None,
    start_val: float | None = None,
    end_label: str | None = None,
    end_val: float | None = None,
    x_axis_name: str = "",
) -> ChartSpec:
    clean_items = [(lbl, round(val, 2)) for lbl, val in items[:10]]
    if len(clean_items) < 2:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    labels: list[str] = []
    assist: list[Any] = []
    pos_vals: list[Any] = []
    neg_vals: list[Any] = []
    total_vals: list[Any] = []

    running = 0.0
    if start_label is not None and start_val is not None:
        s_val = round(start_val, 2)
        labels.append(start_label)
        assist.append(0.0)
        pos_vals.append("-")
        neg_vals.append("-")
        total_vals.append(s_val)
        running = s_val

    for lbl, val in clean_items:
        labels.append(lbl)
        if val >= 0:
            assist.append(round(running, 2))
            pos_vals.append(val)
            neg_vals.append("-")
            total_vals.append("-")
        else:
            assist.append(round(running + val, 2))
            pos_vals.append("-")
            neg_vals.append(abs(val))
            total_vals.append("-")
        running += val

    if end_label is not None:
        e_val = round(end_val if end_val is not None else running, 2)
        labels.append(end_label)
        assist.append(0.0)
        pos_vals.append("-")
        neg_vals.append("-")
        total_vals.append(e_val)
    elif start_val is None:
        labels.append("合计")
        assist.append(0.0)
        pos_vals.append("-")
        neg_vals.append("-")
        total_vals.append(round(running, 2))

    axis_label = _axis_label_style(labels)
    series: list[dict[str, Any]] = [
        {
            "name": "辅助基线",
            "type": "bar",
            "stack": "waterfall",
            "silent": True,
            "itemStyle": {"borderColor": "transparent", "color": "transparent"},
            "emphasis": {"itemStyle": {"borderColor": "transparent", "color": "transparent"}},
            "data": assist,
        },
        {
            "name": "正向增量",
            "type": "bar",
            "stack": "waterfall",
            "barMaxWidth": 34,
            "itemStyle": {"color": "#10b981"},
            "label": {"show": True, "position": "top"},
            "data": pos_vals,
        },
    ]
    legend_names = ["正向增量"]
    if any(v != "-" for v in neg_vals):
        series.append(
            {
                "name": "负向影响",
                "type": "bar",
                "stack": "waterfall",
                "barMaxWidth": 34,
                "itemStyle": {"color": "#f43f5e"},
                "label": {"show": True, "position": "bottom"},
                "data": neg_vals,
            }
        )
        legend_names.append("负向影响")
    if any(v != "-" for v in total_vals):
        series.append(
            {
                "name": "汇总",
                "type": "bar",
                "stack": "waterfall",
                "barMaxWidth": 34,
                "itemStyle": {"color": "#4f46e5"},
                "label": {"show": True, "position": "top"},
                "data": total_vals,
            }
        )
        legend_names.append("汇总")

    option = {
        "title": {"text": title, "left": "left"},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "legend": {"data": legend_names, "top": "bottom"},
        "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 52, "containLabel": True},
        "xAxis": {
            "type": "category",
            **({"name": x_axis_name} if x_axis_name else {}),
            "data": labels,
            **({"axisLabel": axis_label} if axis_label else {}),
        },
        "yAxis": {
            "type": "value",
            "name": metric_name,
            "nameTextStyle": {"align": "left"},
        },
        "series": series,
    }
    return ChartSpec(chart_type="waterfall", title=title, echarts_option=option)


def _build_stacked_spec(
    rows: list[dict[str, Any]],
    time_col: str | None,
    dim_cols: list[str],
    numeric_cols: list[str],
    title: str,
    query_hint: str,
    *,
    area: bool = False,
) -> ChartSpec:
    chart_type: ChartType = "stacked_area" if area else "stacked_bar"
    if time_col and dim_cols and numeric_cols:
        periods = sorted(
            {str(r.get(time_col, "")).strip() for r in rows if str(r.get(time_col, "")).strip()},
            key=period_sort_key,
        )
        if len(periods) >= 2 and len(rows) > len(periods):
            primary_m = _pick_primary_metric(numeric_cols, title, query_hint)
            pivot: dict[str, dict[str, float]] = {}
            for r in rows:
                s_lbl = _format_dim_label(r, dim_cols)
                p_lbl = str(r.get(time_col, "")).strip()
                val = _to_number(r.get(primary_m))
                if p_lbl and val is not None:
                    pivot.setdefault(s_lbl, {})[p_lbl] = pivot.get(s_lbl, {}).get(p_lbl, 0.0) + val
            if pivot:
                ranked = sorted(pivot.keys(), key=lambda k: sum(pivot[k].values()), reverse=True)
                top_series = ranked[:_MAX_SERIES_COUNT]
                option = {
                    "title": {"text": title, "left": "left"},
                    "tooltip": {"trigger": "axis"},
                    "legend": {"type": "scroll", "data": top_series, "top": "bottom"},
                    "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 52, "containLabel": True},
                    "xAxis": {
                        "type": "category",
                        "name": time_col,
                        "data": periods,
                        **({"boundaryGap": False} if area else {}),
                    },
                    "yAxis": {"type": "value", "name": primary_m, "nameTextStyle": {"align": "left"}},
                    "series": [
                        {
                            "name": s_name,
                            "type": "line" if area else "bar",
                            "stack": "total",
                            **(
                                {"smooth": True, "areaStyle": {"opacity": 0.25}}
                                if area
                                else {"barMaxWidth": 34}
                            ),
                            "data": [round(pivot[s_name].get(p, 0.0), 2) for p in periods],
                        }
                        for s_name in top_series
                    ],
                }
                return ChartSpec(chart_type=chart_type, title=title, echarts_option=option)

    non_rate = [c for c in numeric_cols if not _RATE_COL_RE.search(c)]
    selected = (non_rate or numeric_cols)[:4]
    if len(selected) < 2 and not dim_cols:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    plot_rows = rows[:12]
    x_labels = [
        str(r.get(time_col) or "") if time_col else _format_dim_label(r, dim_cols)
        for r in plot_rows
    ]
    axis_label = _axis_label_style(x_labels)
    option = {
        "title": {"text": title, "left": "left"},
        "tooltip": {"trigger": "axis"},
        "legend": {"type": "scroll", "data": selected, "top": "bottom"},
        "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 52, "containLabel": True},
        "xAxis": {
            "type": "category",
            "name": time_col or _format_axis_name(dim_cols),
            "data": x_labels,
            **({"boundaryGap": False} if area else {}),
            **({"axisLabel": axis_label} if axis_label else {}),
        },
        "yAxis": {"type": "value"},
        "series": [
            {
                "name": m_col,
                "type": "line" if area else "bar",
                "stack": "total",
                **(
                    {"smooth": True, "areaStyle": {"opacity": 0.25}}
                    if area
                    else {"barMaxWidth": 34}
                ),
                "data": [round(_to_number(r.get(m_col)) or 0.0, 2) for r in plot_rows],
            }
            for m_col in selected
        ],
    }
    return ChartSpec(chart_type=chart_type, title=title, echarts_option=option)


def _build_horizontal_bar_spec(
    rows: list[dict[str, Any]],
    dim_cols: list[str],
    val_col: str,
    title: str,
) -> ChartSpec:
    pairs = [
        (_format_dim_label(r, dim_cols), round(_to_number(r.get(val_col)) or 0.0, 2))
        for r in rows
    ]
    pairs.sort(key=lambda item: item[1], reverse=True)
    top_pairs = pairs[:12]
    title_obj: dict[str, Any] = {"text": title, "left": "left"}
    if len(pairs) > 12:
        title_obj["subtext"] = f"展示前 12 项（共 {len(pairs)} 项，完整数据见明细）"
    option = {
        "title": title_obj,
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "grid": {
            "left": "4%",
            "right": "8%",
            "top": 86 if "subtext" in title_obj else 66,
            "bottom": 36,
            "containLabel": True,
        },
        "xAxis": {"type": "value", "name": val_col},
        "yAxis": {
            "type": "category",
            "name": _format_axis_name(dim_cols),
            "nameTextStyle": {"align": "left"},
            "data": [k for k, _ in top_pairs],
            "inverse": True,
        },
        "series": [
            {
                "name": val_col,
                "type": "bar",
                "barMaxWidth": 24,
                "label": {"show": True, "position": "right"},
                "data": [v for _, v in top_pairs],
            }
        ],
    }
    return ChartSpec(chart_type="horizontal_bar", title=title, echarts_option=option)


def _build_pareto_spec(
    rows: list[dict[str, Any]],
    dim_cols: list[str],
    val_col: str,
    title: str,
) -> ChartSpec:
    pairs = [
        (_format_dim_label(r, dim_cols), round(_to_number(r.get(val_col)) or 0.0, 2))
        for r in rows
    ]
    pairs = [(k, v) for k, v in pairs if v >= 0]
    pairs.sort(key=lambda item: item[1], reverse=True)
    total = sum(v for _, v in pairs)
    if len(pairs) < 2 or total <= 0:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    top_pairs = pairs[:12]
    x_labels = [k for k, _ in top_pairs]
    y_vals = [v for _, v in top_pairs]
    cum_pcts: list[float] = []
    acc = 0.0
    for v in y_vals:
        acc += v
        cum_pcts.append(round(acc / total * 100.0, 2))

    title_obj: dict[str, Any] = {"text": title, "left": "left"}
    if len(pairs) > 12:
        title_obj["subtext"] = f"帕累托展示前 12 项（按全量合计 {round(total, 2)} 计算累计占比）"
    axis_label = _axis_label_style(x_labels)

    option = {
        "title": title_obj,
        "tooltip": {"trigger": "axis"},
        "legend": {"data": [val_col, "累计占比 (%)"], "top": "bottom"},
        "grid": {
            "left": "4%",
            "right": "5%",
            "top": 86 if "subtext" in title_obj else 66,
            "bottom": 52,
            "containLabel": True,
        },
        "xAxis": {
            "type": "category",
            "name": _format_axis_name(dim_cols),
            "data": x_labels,
            **({"axisLabel": axis_label} if axis_label else {}),
        },
        "yAxis": [
            {"type": "value", "name": val_col, "nameTextStyle": {"align": "left"}},
            {"type": "value", "name": "累计占比 (%)", "min": 0, "max": 100, "nameTextStyle": {"align": "right"}},
        ],
        "series": [
            {"name": val_col, "type": "bar", "barMaxWidth": 32, "yAxisIndex": 0, "data": y_vals},
            {
                "name": "累计占比 (%)",
                "type": "line",
                "smooth": True,
                "yAxisIndex": 1,
                "data": cum_pcts,
                "markLine": {
                    "silent": True,
                    "lineStyle": {"type": "dashed", "color": "#f43f5e"},
                    "data": [{"yAxis": 80, "name": "80% 帕累托线"}],
                },
            },
        ],
    }
    return ChartSpec(chart_type="pareto", title=title, echarts_option=option)


def build_chart_spec(
    rows: list[dict[str, Any]],
    columns: list[str],
    *,
    title: str,
    query_hint: str = "",
    period_attribution: dict[str, Any] | None = None,
) -> ChartSpec:
    """Choose the best chart type and generate a complete ECharts option dictionary."""
    if len(rows) <= 1 or not columns:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    time_col = detect_time_column(columns, rows)
    exclude = {time_col} if time_col else set()
    numeric_cols = detect_numeric_columns(columns, rows, exclude=exclude)
    if not numeric_cols:
        return ChartSpec(chart_type="table_only", title=title, echarts_option={})

    non_numeric = [c for c in columns if c not in numeric_cols]
    dim_cols = [c for c in columns if c != time_col and c not in numeric_cols]
    fallback_note = ""

    custom_req = detect_custom_chart_request(title, query_hint)
    if custom_req and custom_req[0] == "map":
        fallback_note = "当前环境未加载地理 GeoJSON 地图包，已自动切换为地区对比图表展示"

    # Route explicit user/card chart-type intent first
    requested = _detect_requested_chart(title, query_hint)
    if requested == "heatmap":
        if time_col and dim_cols:
            val_col = _pick_primary_metric(numeric_cols, title, query_hint)
            return _build_heatmap_spec(rows, time_col, dim_cols[0], val_col, title, is_time_x=True)
        if len(dim_cols) >= 2:
            val_col = _pick_primary_metric(numeric_cols, title, query_hint)
            return _build_heatmap_spec(rows, dim_cols[0], dim_cols[1], val_col, title, is_time_x=False)
        fallback_note = "绘制热力图需要至少 2 个分类或时间维度，已自动切换为内置图表展示"
    elif requested == "scatter":
        if len(numeric_cols) >= 2:
            x_col, y_col = numeric_cols[0], numeric_cols[1]
            amount_col, rate_col = _pick_amount_and_rate_cols(numeric_cols, title, query_hint)
            if amount_col and rate_col:
                x_col, y_col = amount_col, rate_col
            size_col = next((c for c in numeric_cols if c not in {x_col, y_col}), None)
            return _build_scatter_spec(rows, non_numeric or dim_cols, x_col, y_col, size_col, title)
        fallback_note = "绘制四象限散点图需要至少 2 个数值指标，已自动切换为内置图表展示"
    elif requested == "funnel" and non_numeric:
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        spec = _build_funnel_spec(rows, non_numeric, val_col, title)
        if spec.chart_type != "table_only":
            return spec
        fallback_note = "当前数据暂不满足漏斗图要求，已自动切换为内置图表展示"
    elif requested == "waterfall":
        if period_attribution and period_attribution.get("contributions"):
            contribs = [
                (str(c.get("dimension") or "未知"), float(c.get("delta") or 0.0))
                for c in period_attribution["contributions"][:10]
            ]
            spec = _build_waterfall_spec(
                contribs,
                title,
                str(period_attribution.get("metric_column") or numeric_cols[0]),
                start_label="基期",
                start_val=float(period_attribution.get("baseline_total") or 0.0),
                end_label="当期",
                end_val=float(period_attribution.get("target_total") or 0.0),
                x_axis_name=str(period_attribution.get("dimension_column") or "归因维度"),
            )
            if spec.chart_type != "table_only":
                return spec
        if non_numeric:
            val_col = next(
                (c for c in numeric_cols if any(k in c.lower() for k in ("delta", "diff", "change", "增减", "变动", "净增"))),
                _pick_primary_metric(numeric_cols, title, query_hint),
            )
            items = [(_format_dim_label(r, non_numeric), _to_number(r.get(val_col)) or 0.0) for r in rows]
            spec = _build_waterfall_spec(
                items,
                title,
                val_col,
                x_axis_name=_format_axis_name(non_numeric),
            )
            if spec.chart_type != "table_only":
                return spec
        fallback_note = "当前数据暂不满足瀑布图要求，已自动切换为内置图表展示"
    elif requested in {"stacked_bar", "stacked_area"}:
        spec = _build_stacked_spec(
            rows,
            time_col,
            dim_cols,
            numeric_cols,
            title,
            query_hint,
            area=(requested == "stacked_area"),
        )
        if spec.chart_type != "table_only":
            return spec
        fallback_note = "绘制堆叠图需要多个子维度或可累加指标，已自动切换为内置图表展示"
    elif requested == "pareto" and non_numeric:
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        spec = _build_pareto_spec(rows, non_numeric, val_col, title)
        if spec.chart_type != "table_only":
            return spec
        fallback_note = "当前数据包含负值或不足两项，无法计算帕累托累计占比，已自动切换为内置图表展示"
    elif requested == "horizontal_bar" and non_numeric:
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        return _build_horizontal_bar_spec(rows, non_numeric, val_col, title)
    elif requested == "pie" and non_numeric:
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        pie_pairs = [
            (_format_dim_label(r, non_numeric), round(_to_number(r.get(val_col)) or 0.0, 2))
            for r in rows
        ]
        pie_pairs = [(k, v) for k, v in pie_pairs if v >= 0][:10]
        if len(pie_pairs) >= 2:
            option = {
                "title": {"text": title, "left": "center"},
                "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                "legend": {"type": "scroll", "orient": "horizontal", "bottom": 0},
                "series": [
                    {
                        "name": val_col,
                        "type": "pie",
                        "center": ["50%", "44%"],
                        "radius": ["40%", "66%"],
                        "data": [{"name": k, "value": v} for k, v in pie_pairs],
                    }
                ],
            }
            return ChartSpec(chart_type="pie", title=title, echarts_option=option)
        fallback_note = "当前数据含负值或条目不足，无法绘制环形图，已自动切换为内置图表展示"
    elif requested == "line" and non_numeric:
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        plot_rows = rows[:12]
        x_labels = [
            str(r.get(time_col) or "") if time_col else _format_dim_label(r, non_numeric)
            for r in plot_rows
        ]
        option = {
            "title": {"text": title, "left": "left"},
            "tooltip": {"trigger": "axis"},
            "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 44, "containLabel": True},
            "xAxis": {
                "type": "category",
                "name": time_col or _format_axis_name(non_numeric),
                "data": x_labels,
                "boundaryGap": False,
            },
            "yAxis": {"type": "value", "name": val_col, "nameTextStyle": {"align": "left"}},
            "series": [
                {
                    "name": val_col,
                    "type": "line",
                    "smooth": True,
                    "areaStyle": {"opacity": 0.14},
                    "data": [round(_to_number(r.get(val_col)) or 0.0, 2) for r in plot_rows],
                }
            ],
        }
        return ChartSpec(chart_type="line", title=title, echarts_option=option)
    elif requested == "bar" and non_numeric and not time_col:
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        pairs = [
            (_format_dim_label(r, non_numeric), round(_to_number(r.get(val_col)) or 0.0, 2))
            for r in rows
        ]
        pairs.sort(key=lambda item: item[1], reverse=True)
        top_pairs = pairs[:_MAX_CATEGORY_ITEMS]
        x_labels = [k for k, _ in top_pairs]
        axis_label = _axis_label_style(x_labels)
        option = {
            "title": {"text": title, "left": "left"},
            "tooltip": {"trigger": "axis"},
            "grid": {"left": "4%", "right": "4%", "top": 66, "bottom": 44, "containLabel": True},
            "xAxis": {
                "type": "category",
                "name": _format_axis_name(non_numeric),
                "data": x_labels,
                **({"axisLabel": axis_label} if axis_label else {}),
            },
            "yAxis": {"type": "value", "name": val_col, "nameTextStyle": {"align": "left"}},
            "series": [
                {"name": val_col, "type": "bar", "barMaxWidth": 36, "data": [v for _, v in top_pairs]},
            ],
        }
        return ChartSpec(chart_type="bar", title=title, echarts_option=option)

    # Auto-detect funnel for dedicated conversion stage tables
    if (
        requested is None
        and not time_col
        and 2 <= len(rows) <= 8
        and non_numeric
        and (
            any(_FUNNEL_COL_RE.search(c) for c in non_numeric)
            or _FUNNEL_HINT_RE.search(f"{title} {query_hint}")
        )
    ):
        val_col = _pick_primary_metric(numeric_cols, title, query_hint)
        spec = _build_funnel_spec(rows, non_numeric, val_col, title)
        if spec.chart_type != "table_only":
            return spec

    spec = _build_default_chart_spec(
        rows,
        columns,
        time_col=time_col,
        numeric_cols=numeric_cols,
        non_numeric=non_numeric,
        title=title,
        query_hint=query_hint,
    )
    if fallback_note and spec.chart_type != "table_only" and not spec.note:
        spec.note = fallback_note
    return spec


def _build_default_chart_spec(
    rows: list[dict[str, Any]],
    columns: list[str],
    *,
    time_col: str | None,
    numeric_cols: list[str],
    non_numeric: list[str],
    title: str,
    query_hint: str,
) -> ChartSpec:

    if time_col:
        series_dims = [c for c in columns if c != time_col and c not in numeric_cols]
        unique_periods = sorted(
            {str(r.get(time_col, "")) for r in rows if str(r.get(time_col, "")).strip()},
            key=period_sort_key,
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
                        "name": time_col,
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
                "xAxis": {
                    "type": "category",
                    "name": time_col,
                    "data": x_labels,
                    "boundaryGap": False,
                },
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
            "xAxis": {"type": "category", "name": time_col, "data": x_labels},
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
                "name": _format_axis_name(non_numeric),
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
                "name": _format_axis_name(non_numeric),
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
    if len(selected_metrics) >= 2:
        scales = [
            (m_col, max((abs(_to_number(r.get(m_col)) or 0.0) for r in plot_rows), default=0.0))
            for m_col in selected_metrics
        ]
        pos_scales = sorted(((m, s) for m, s in scales if s > 0), key=lambda kv: kv[1], reverse=True)
        if len(pos_scales) >= 2:
            high_s = pos_scales[0][1]
            low_s = pos_scales[-1][1]
            if high_s / low_s >= 15.0:
                left_cols = [m for m, s in scales if s >= high_s / 5.0]
                right_cols = [m for m in selected_metrics if m not in left_cols]
                if left_cols and right_cols:
                    dual_series: list[dict[str, Any]] = [
                        {
                            "name": m_col,
                            "type": "bar",
                            "barMaxWidth": 28,
                            "yAxisIndex": 0,
                            "data": [round(_to_number(r.get(m_col)) or 0.0, 2) for r in plot_rows],
                        }
                        for m_col in left_cols
                    ] + [
                        {
                            "name": m_col,
                            "type": "line",
                            "smooth": True,
                            "yAxisIndex": 1,
                            "data": [round(_to_number(r.get(m_col)) or 0.0, 2) for r in plot_rows],
                        }
                        for m_col in right_cols
                    ]
                    dual_option = {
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
                            "name": _format_axis_name(non_numeric),
                            "data": x_labels,
                            **({"axisLabel": axis_label} if axis_label else {}),
                        },
                        "yAxis": [
                            {
                                "type": "value",
                                "name": _format_axis_name(left_cols),
                                "nameTextStyle": {"align": "left"},
                            },
                            {
                                "type": "value",
                                "name": _format_axis_name(right_cols),
                                "nameTextStyle": {"align": "right"},
                            },
                        ],
                        "series": dual_series,
                    }
                    return ChartSpec(
                        chart_type="dual_axis",
                        title=title,
                        echarts_option=dual_option,
                        note="检测到指标量纲差异较大，已自动启用左右双 Y 轴展示",
                    )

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
            "name": _format_axis_name(non_numeric),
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
