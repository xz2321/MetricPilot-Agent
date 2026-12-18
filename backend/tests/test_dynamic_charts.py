"""Tests for dynamic LLM ECharts generation, XSS/topology sanitization, and fallback notices."""

import json
from typing import Any

from langchain_core.messages import AIMessage

from metric_pilot.agents.analysis_agent import run_analysis_and_viz_async
from metric_pilot.analytics.charts import build_chart_spec, detect_custom_chart_request
from metric_pilot.analytics.dynamic_charts import sanitize_and_validate_echarts_option
from metric_pilot.scripts.eval_charts import score_chart_case


class _FakeChartLLM:
    def __init__(self, payload: dict[str, Any] | str) -> None:
        self._payload = payload
        self.calls = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        del messages
        self.calls += 1
        text = (
            self._payload
            if isinstance(self._payload, str)
            else json.dumps(self._payload, ensure_ascii=False)
        )
        return AIMessage(content=text)


def test_detect_custom_chart_request_variants():
    assert detect_custom_chart_request("各渠道能力对比", "用雷达图展示各渠道能力") == ("radar", "雷达图")
    assert detect_custom_chart_request("流向分析", "画桑基图看渠道流向") == ("sankey", "桑基图")
    assert detect_custom_chart_request("品类层级", "用旭日图看销售占比") == ("sunburst", "旭日图")
    assert detect_custom_chart_request("树图", "用矩形树图展示") == ("treemap", "矩形树图")
    assert detect_custom_chart_request("构成", "南丁格尔玫瑰图") == ("rose", "南丁格尔玫瑰图")
    assert detect_custom_chart_request("分布", "箱线图看客单价") == ("boxplot", "箱线图")
    assert detect_custom_chart_request("完成率", "画个仪表盘看目标达成") == ("gauge", "仪表盘")
    assert detect_custom_chart_request("区域销售", "用中国地图看各大区GMV") == ("map", "地理地图")
    assert detect_custom_chart_request("月度趋势", "2025年每月GMV变化") is None


def test_sanitize_blocks_xss_cycles_and_disallowed_types():
    rows = [
        {"channel": "抖音直播间", "gmv": 340016.62, "gross_margin": 50.2},
        {"channel": "天猫旗舰店", "gmv": 520000.0, "gross_margin": 53.1},
    ]

    # Blocks JS function / XSS strings
    xss_opt = {
        "tooltip": {"formatter": "function(p){ return '<script>alert(1)</script>'; }"},
        "radar": {"indicator": [{"name": "GMV", "max": 600000}]},
        "series": [{"type": "radar", "data": [{"name": "抖音直播间", "value": [340016.62]}]}],
    }
    clean, err = sanitize_and_validate_echarts_option(xss_opt, title="安全测试", rows=rows)
    assert clean is None
    assert "不安全" in err

    # Blocks disallowed series types (map / custom)
    bad_type = {"series": [{"type": "map", "data": [{"name": "华东", "value": 340016.62}]}]}
    clean, err = sanitize_and_validate_echarts_option(bad_type, title="地图测试", rows=rows)
    assert clean is None
    assert "不支持" in err

    # Blocks cyclic sankey graphs
    cyclic_sankey = {
        "series": [
            {
                "type": "sankey",
                "data": [{"name": "A"}, {"name": "B"}],
                "links": [
                    {"source": "A", "target": "B", "value": 340016.62},
                    {"source": "B", "target": "A", "value": 100.0},
                ],
            }
        ]
    }
    clean, err = sanitize_and_validate_echarts_option(cyclic_sankey, title="循环桑基", rows=rows)
    assert clean is None
    assert "循环" in err

    # Accepts valid radar with grounded numbers
    good_radar = {
        "radar": {
            "indicator": [
                {"name": "GMV", "max": 600000},
                {"name": "毛利率", "max": 100},
            ]
        },
        "series": [
            {
                "type": "radar",
                "data": [
                    {"name": "抖音直播间", "value": [340016.62, 50.2]},
                    {"name": "天猫旗舰店", "value": [520000.0, 53.1]},
                ],
            }
        ],
    }
    clean, err = sanitize_and_validate_echarts_option(good_radar, title="渠道雷达图", rows=rows)
    assert clean is not None
    assert err == ""
    assert clean["series"][0]["type"] == "radar"


async def test_run_analysis_and_viz_async_generates_dynamic_radar_and_falls_back_cleanly():
    sql_results = [
        {
            "sub_query": "用雷达图对比各渠道的GMV和毛利率",
            "columns": ["channel_name", "gmv", "gross_margin"],
            "rows": [
                {"channel_name": "天猫旗舰店", "gmv": 520000.0, "gross_margin": 53.1},
                {"channel_name": "抖音直播间", "gmv": 340016.62, "gross_margin": 50.2},
                {"channel_name": "微信小程序", "gmv": 280000.0, "gross_margin": 54.0},
            ],
        }
    ]

    # 1. Successful dynamic radar generation
    events_ok: list[dict[str, Any]] = []
    good_llm = _FakeChartLLM(
        {
            "radar": {
                "indicator": [
                    {"name": "gmv", "max": 600000},
                    {"name": "gross_margin", "max": 65},
                ]
            },
            "series": [
                {
                    "type": "radar",
                    "data": [
                        {"name": "天猫旗舰店", "value": [520000.0, 53.1]},
                        {"name": "抖音直播间", "value": [340016.62, 50.2]},
                    ],
                }
            ],
        }
    )
    res_ok = await run_analysis_and_viz_async(
        "用雷达图对比各渠道的GMV和毛利率",
        sql_results,
        llm=good_llm,
        stream_writer=events_ok.append,
    )
    assert good_llm.calls == 1
    assert res_ok["chart_spec"]["chart_type"] == "dynamic"
    assert res_ok["chart_spec"]["is_dynamic"] is True
    assert "雷达图" in res_ok["chart_spec"]["note"]
    chart_events = [e for e in events_ok if e.get("type") == "chart"]
    assert chart_events[0]["is_dynamic"] is True
    assert chart_events[0]["note"]
    step_events = [e for e in events_ok if e.get("type") == "agent_step"]
    running = {(e["agent"], e["step"]) for e in step_events if e["status"] == "running"}
    done = {(e["agent"], e["step"]) for e in step_events if e["status"] == "done"}
    assert running.issubset(done)

    # 2. Malformed/hallucinated LLM output safely falls back with note
    events_fb: list[dict[str, Any]] = []
    bad_llm = _FakeChartLLM({"series": [{"type": "radar", "data": [{"value": [99999999.0]}]}]})
    res_fb = await run_analysis_and_viz_async(
        "用雷达图对比各渠道的GMV和毛利率",
        sql_results,
        llm=bad_llm,
        stream_writer=events_fb.append,
    )
    assert res_fb["chart_spec"]["chart_type"] == "dual_axis"
    assert res_fb["chart_spec"]["is_dynamic"] is False
    assert "雷达图" in res_fb["chart_spec"]["note"]
    assert "降级" in res_fb["chart_spec"]["note"]

    # 3. Map request degrades cleanly without invoking LLM
    map_llm = _FakeChartLLM({})
    res_map = await run_analysis_and_viz_async(
        "用中国地图展示各大区GMV",
        [
            {
                "sub_query": "用中国地图展示各大区GMV",
                "columns": ["region", "gmv"],
                "rows": [
                    {"region": "华东", "gmv": 600281.08},
                    {"region": "华北", "gmv": 448769.37},
                ],
            }
        ],
        llm=map_llm,
    )
    assert map_llm.calls == 0
    assert res_map["chart_spec"]["chart_type"] == "bar"
    assert "GeoJSON" in res_map["chart_spec"]["note"]


def test_builtin_incompatible_request_sets_transparent_fallback_note():
    spec = build_chart_spec(
        [{"region": "华东", "gmv": 600281.08}, {"region": "华北", "gmv": 448769.37}],
        ["region", "gmv"],
        title="各大区散点图",
        query_hint="用四象限散点图展示各大区GMV",
    )
    assert spec.chart_type == "bar"
    assert "散点图" in spec.note
    assert "2 个数值指标" in spec.note


async def test_single_row_gauge_preserves_raw_query_chart_intent():
    raw_query = "用仪表盘展示2025年全渠道整体毛利率"
    rewritten_query = "2025年全渠道整体毛利率"
    assert detect_custom_chart_request("", f"{raw_query} {rewritten_query}") == ("gauge", "仪表盘")

    gauge_llm = _FakeChartLLM(
        {
            "series": [
                {
                    "type": "gauge",
                    "min": 0,
                    "max": 100,
                    "data": [{"value": 51.68, "name": "整体毛利率(%)"}],
                }
            ]
        }
    )
    res = await run_analysis_and_viz_async(
        rewritten_query,
        [
            {
                "sub_query": rewritten_query,
                "columns": ["gross_margin_rate", "gross_profit", "net_sales"],
                "rows": [
                    {
                        "gross_margin_rate": 51.68,
                        "gross_profit": 832196.33,
                        "net_sales": 1610144.33,
                    }
                ],
            }
        ],
        raw_query=raw_query,
        llm=gauge_llm,
    )
    assert gauge_llm.calls == 1
    spec = res["chart_spec"]
    assert spec["chart_type"] == "dynamic"
    assert spec["is_dynamic"] is True
    assert spec["echarts_option"]["series"][0]["type"] == "gauge"
    assert "仪表盘" in spec["note"]


def test_score_chart_case_across_all_three_tiers():
    # Tier 1: builtin heatmap passes
    t1_case = {
        "id": "chart_t1_heatmap",
        "tier": "builtin_analyst",
        "query": "用热力图展示渠道品类GMV",
        "expected_chart_types": ["heatmap"],
        "expected_series_types": ["heatmap"],
        "expect_dynamic": False,
        "forbid_dynamic_step": True,
    }
    t1_res = score_chart_case(
        t1_case,
        rows=[{"channel": "天猫", "category": "音频", "gmv": 100.0}],
        chart={
            "chart_type": "heatmap",
            "title": "渠道品类热力图",
            "option": {"series": [{"type": "heatmap", "data": [[0, 0, 100.0]]}]},
        },
        steps=[{"agent": "analysis_agent", "step": "确定性统计分析与图表生成", "status": "done"}],
    )
    assert t1_res["passed"] is True

    # Tier 2: dynamic gauge passes when grounded, fails when ungrounded/XSS
    t2_case = {
        "id": "chart_t2_gauge",
        "tier": "dynamic_llm",
        "query": "用仪表盘展示毛利率",
        "expected_chart_types": ["dynamic"],
        "expected_series_types": ["gauge"],
        "expect_dynamic": True,
        "note_contains": "仪表盘",
    }
    t2_ok = score_chart_case(
        t2_case,
        rows=[{"gross_margin_rate": 51.68}],
        chart={
            "chart_type": "dynamic",
            "title": "毛利率仪表盘",
            "is_dynamic": True,
            "note": "已根据您的需求由 AI 动态生成「仪表盘」",
            "option": {"series": [{"type": "gauge", "data": [{"value": 51.68}]}]},
        },
        steps=[{"agent": "analysis_agent", "step": "动态生成自定义图表（仪表盘）", "status": "done"}],
    )
    assert t2_ok["passed"] is True

    t2_bad = score_chart_case(
        t2_case,
        rows=[{"gross_margin_rate": 51.68}],
        chart={
            "chart_type": "dynamic",
            "title": "毛利率仪表盘",
            "is_dynamic": True,
            "note": "已根据您的需求由 AI 动态生成「仪表盘」",
            "option": {
                "tooltip": {"formatter": "function(p){ return '<script>alert(1)</script>'; }"},
                "series": [{"type": "gauge", "data": [{"value": 99.99}]}],
            },
        },
        steps=[],
    )
    assert t2_bad["passed"] is False
    assert t2_bad["safety_and_grounding_ok"] is False

    # Tier 3: GeoJSON fallback passes cleanly without triggering dynamic step
    t3_case = {
        "id": "chart_t3_map_fallback",
        "tier": "graceful_fallback",
        "query": "用中国地图看各大区GMV",
        "expected_chart_types": ["bar", "pie", "horizontal_bar"],
        "expect_dynamic": False,
        "forbid_dynamic_step": True,
        "note_contains": "GeoJSON",
    }
    t3_ok = score_chart_case(
        t3_case,
        rows=[{"region": "华东", "gmv": 600281.08}, {"region": "华北", "gmv": 448769.37}],
        chart={
            "chart_type": "pie",
            "title": "各大区GMV",
            "note": "当前环境未加载地理 GeoJSON 地图包，已自动切换为地区对比图表展示",
            "option": {"series": [{"type": "pie", "data": [{"name": "华东", "value": 600281.08}]}]},
        },
        steps=[{"agent": "analysis_agent", "step": "确定性统计分析与图表生成", "status": "done"}],
    )
    assert t3_ok["passed"] is True

    # Tier 3b: scalar 1-row non-gauge query does not fabricate a chart
    t3_scalar_case = {
        "id": "chart_t3_scalar_no_bogus_chart",
        "tier": "graceful_fallback",
        "query": "用桑基图展示2025年全渠道总GMV这一个汇总值",
        "expect_chart_present": False,
        "expected_chart_types": [],
        "expect_dynamic": False,
        "forbid_dynamic_step": True,
    }
    t3_scalar_ok = score_chart_case(
        t3_scalar_case,
        rows=[{"gmv": 1668761.96}],
        chart=None,
        steps=[{"agent": "sql_agent", "step": "生成与执行 SQL", "status": "done"}],
    )
    assert t3_scalar_ok["passed"] is True

    t3_scalar_bad = score_chart_case(
        t3_scalar_case,
        rows=[{"gmv": 1668761.96}],
        chart={
            "chart_type": "dynamic",
            "is_dynamic": True,
            "option": {"series": [{"type": "sankey", "data": []}]},
        },
        steps=[],
    )
    assert t3_scalar_bad["passed"] is False
