"""Bounded LLM fallback generator & security sanitizer for non-template ECharts options."""

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object
from metric_pilot.analytics.charts import ChartSpec
from metric_pilot.analytics.time_series import _to_number
from metric_pilot.config.logging import get_logger

logger = get_logger(__name__)

ALLOWED_DYNAMIC_SERIES_TYPES: frozenset[str] = frozenset(
    {
        "bar",
        "line",
        "pie",
        "scatter",
        "radar",
        "sankey",
        "treemap",
        "sunburst",
        "boxplot",
        "funnel",
        "heatmap",
        "gauge",
        "pictorialBar",
        "effectScatter",
    }
)

_UNSAFE_JS_RE = re.compile(
    r"(?:\bfunction\s*\(|=>|<\s*script|javascript:|onerror\s*=|onload\s*=|\beval\s*\(|\bnew\s+Function|\bwindow\.|\bdocument\.)",
    re.IGNORECASE,
)

DYNAMIC_CHART_SYSTEM = """你是 MetricPilot 的资深 ECharts 5 数据可视化专家。用户请求了一种标准模板之外的高级图表，请你严格基于给定的真实查询结果，生成**纯 JSON** 的 ECharts 5 `option` 配置。

### 严格规则
1. **只输出纯 JSON 对象**（不要 Markdown 代码块、不要注释、不要解释文本）。
2. **禁止任何 JavaScript 代码**：绝不允许出现 `function(...)`、`=>`、`<script>` 等字符串；`formatter` 只能用 ECharts 模板字符串（如 `"{b}: {c}"`）或省略。
3. **100% 忠实于输入数据**：所有数值与维度名称必须直接来自提供的 `rows`，严禁编造虚构数字。
4. **结构必须符合 ECharts 5 规范**：
   - `radar`（雷达图）：必须提供非空 `radar.indicator`（含 `name` 和合理 `max`）以及 `series: [{"type": "radar", "data": [{"name": "...", "value": [...]}]}]`；多个指标量纲差异大时，各 indicator 的 `max` 应略高于该维度最大值。
   - `sankey`（桑基图）：节点放在 `series[0].data`（去重后的 `[{"name": "..."}]`），流向放在 `series[0].links`（`[{"source": "...", "target": "...", "value": ...}]`），**严禁出现环路或 source==target 自环**。
   - `treemap` / `sunburst`（矩形树图/旭日图）：使用嵌套 `{"name": "...", "value": ..., "children": [...]}` 放进 `series[0].data`。
   - `rose`（南丁格尔玫瑰图）：使用 `type: "pie"`、`roseType: "area"`、`radius: ["18%", "70%"]`。
   - `boxplot`（箱线图）：计算各组 `[min, Q1, median, Q3, max]` 五元组放进 `series[0].data`，配置类目 `xAxis`。
   - `polar`（极坐标图）：配置 `polar: {}`、`angleAxis`、`radiusAxis` 和 `series`（`coordinateSystem: "polar"`）。
   - `gauge`（仪表盘）：使用 `type: "gauge"`、`min`/`max` 和 `data: [{"value": ..., "name": "..."}]`。
5. 允许的 `series[].type` 仅限：`bar`, `line`, `pie`, `scatter`, `radar`, `sankey`, `treemap`, `sunburst`, `boxplot`, `funnel`, `heatmap`, `gauge`, `pictorialBar`, `effectScatter`（禁止 `map` / `geo` / `custom`）。"""


def _contains_unsafe_js(obj: Any) -> bool:
    if isinstance(obj, str):
        return bool(_UNSAFE_JS_RE.search(obj))
    if isinstance(obj, dict):
        return any(_contains_unsafe_js(k) or _contains_unsafe_js(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_contains_unsafe_js(item) for item in obj)
    return False


def _collect_row_numbers(rows: list[dict[str, Any]]) -> set[float]:
    nums: set[float] = set()
    for row in rows:
        for val in row.values():
            parsed = _to_number(val)
            if parsed is not None:
                nums.add(float(parsed))
                nums.add(abs(float(parsed)))
    return nums


def _collect_series_numbers(obj: Any, out: list[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        out.append(float(obj))
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in {"radius", "center", "top", "bottom", "left", "right", "max", "min"}:
                continue
            _collect_series_numbers(v, out)
        return
    if isinstance(obj, list):
        for item in obj:
            _collect_series_numbers(item, out)


def _is_acyclic_sankey(links: list[dict[str, Any]]) -> bool:
    adj: dict[str, list[str]] = {}
    nodes: set[str] = set()
    for link in links:
        if not isinstance(link, dict):
            return False
        src = str(link.get("source") or "").strip()
        dst = str(link.get("target") or "").strip()
        val = _to_number(link.get("value"))
        if not src or not dst or src == dst or val is None or val < 0:
            return False
        nodes.add(src)
        nodes.add(dst)
        adj.setdefault(src, []).append(dst)

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def _dfs(u: str) -> bool:
        state[u] = 1
        for nxt in adj.get(u, []):
            st = state.get(nxt, 0)
            if st == 1:
                return False
            if st == 0 and not _dfs(nxt):
                return False
        state[u] = 2
        return True

    return all(_dfs(n) for n in nodes if state.get(n, 0) == 0)


def sanitize_and_validate_echarts_option(
    raw_option: Any,
    *,
    title: str,
    rows: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str]:
    """Validate LLM-generated ECharts JSON against XSS, type allowlist, topology, and grounding."""
    if not isinstance(raw_option, dict) or not raw_option:
        return None, "模型未返回有效的图表 JSON 配置"

    if _contains_unsafe_js(raw_option):
        return None, "检测到不安全的脚本内容，已拒绝执行"

    option = dict(raw_option)
    series_raw = option.get("series")
    if isinstance(series_raw, dict):
        series_list = [series_raw]
    elif isinstance(series_raw, list):
        series_list = list(series_raw)
    else:
        return None, "缺少有效的 series 数据系列"

    if not series_list:
        return None, "图表 series 为空"

    clean_series: list[dict[str, Any]] = []
    for item in series_list:
        if not isinstance(item, dict):
            return None, "series 项格式错误"
        s_type = str(item.get("type") or "").strip()
        if s_type not in ALLOWED_DYNAMIC_SERIES_TYPES:
            return None, f"不支持动态渲染 `{s_type or '未知'}` 类型图表"

        if s_type == "radar":
            radar_cfg = option.get("radar")
            indicators = (
                radar_cfg.get("indicator")
                if isinstance(radar_cfg, dict)
                else (radar_cfg[0].get("indicator") if isinstance(radar_cfg, list) and radar_cfg and isinstance(radar_cfg[0], dict) else None)
            )
            if not isinstance(indicators, list) or not indicators:
                return None, "雷达图缺少 indicator 维度定义"
            if not isinstance(item.get("data"), list) or not item["data"]:
                return None, "雷达图缺少 data 数值系列"
        elif s_type == "sankey":
            nodes = item.get("data") if isinstance(item.get("data"), list) else item.get("nodes")
            links = item.get("links")
            if not isinstance(nodes, list) or not nodes or not isinstance(links, list) or not links:
                return None, "桑基图缺少节点或流向 links 数据"
            if not _is_acyclic_sankey(links):
                return None, "桑基图存在循环引用或非法流向"
        else:
            if not isinstance(item.get("data"), list) or not item["data"]:
                return None, f"{s_type} 系列缺少有效 data"

        clean_series.append(item)

    row_nums = _collect_row_numbers(rows)
    if row_nums:
        series_nums: list[float] = []
        _collect_series_numbers(clean_series, series_nums)
        if not series_nums:
            return None, "生成的图表不包含任何有效数值"
        grounded = any(
            any(abs(sn - rn) <= max(0.05, abs(rn) * 0.02) for rn in row_nums)
            for sn in series_nums
        )
        if not grounded:
            return None, "图表数值未与底层查询结果匹配，已拦截防止幻觉"

    option["series"] = clean_series
    if not isinstance(option.get("title"), dict):
        option["title"] = {"text": title, "left": "left"}
    elif not option["title"].get("text"):
        option["title"] = {**option["title"], "text": title}
    if "tooltip" not in option:
        option["tooltip"] = {"trigger": "item"}

    return option, ""


async def generate_dynamic_chart_spec(
    llm: Any,
    *,
    rows: list[dict[str, Any]],
    columns: list[str],
    title: str,
    query_hint: str,
    requested_kind: str,
    requested_label: str,
) -> tuple[ChartSpec | None, str]:
    """Ask LLM to synthesize a pure-JSON ECharts config and validate it strictly."""
    if requested_kind == "map":
        return None, "当前环境未加载地理 GeoJSON 地图包"

    sample_rows = rows[:40]
    human_msg = (
        f"图表标题：{title}\n"
        f"用户请求：{query_hint or title}\n"
        f"目标图表类型：{requested_label} ({requested_kind})\n"
        f"数据列：{json.dumps(columns, ensure_ascii=False)}\n"
        f"总行数：{len(rows)}（以下提供前 {len(sample_rows)} 行真实数据）：\n"
        f"{json.dumps(sample_rows, ensure_ascii=False, default=str)}"
    )

    try:
        resp = await llm.ainvoke(
            [
                SystemMessage(content=DYNAMIC_CHART_SYSTEM),
                HumanMessage(content=human_msg),
            ]
        )
        raw_opt = _parse_json_object(_extract_text(resp.content))
    except Exception as exc:
        logger.warning("dynamic_chart_llm_failed", kind=requested_kind, error=str(exc))
        return None, "模型未能生成合法 JSON 配置"

    clean_opt, err = sanitize_and_validate_echarts_option(
        raw_opt,
        title=title,
        rows=rows,
    )
    if clean_opt is None:
        logger.warning("dynamic_chart_validation_rejected", kind=requested_kind, reason=err)
        return None, err

    return (
        ChartSpec(
            chart_type="dynamic",
            title=title,
            echarts_option=clean_opt,
            note=f"已根据您的需求由 AI 动态生成「{requested_label}」",
            is_dynamic=True,
        ),
        "",
    )
