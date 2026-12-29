"""Tests for per-user analysis preferences prompt injection and metric version diffs."""

from metric_pilot.agents.orchestrator_prompts import (
    build_supervisor_human,
    build_synthesizer_human,
    format_user_preferences_prompt,
)
from metric_pilot.ingestion.metric_versions import compute_metric_diff_summary


def test_format_user_preferences_prompt():
    assert format_user_preferences_prompt(None) == ""
    assert format_user_preferences_prompt({}) == ""

    text = format_user_preferences_prompt(
        {
            "default_time_range": "近30天",
            "default_unit": "万元（保留2位小数）",
            "concise_mode": True,
            "max_bullets": 5,
            "preferred_dimensions": ["渠道", "品类"],
            "custom_instructions": "重点关注毛利率变化",
        }
    )
    assert "近30天" in text
    assert "万元" in text
    assert "简洁干练" in text
    assert "不超过 5 条" in text
    assert "渠道、品类" in text
    assert "重点关注毛利率变化" in text


def test_prompts_inject_preferences_only_when_present():
    plain_sup = build_supervisor_human(
        query="看趋势",
        kb_name="retail_demo",
        catalog_summary="{}",
        history=[],
        enabled_mcp_tools=[],
        allow_clarification=True,
        clarification_round=0,
    )
    assert "用户个人分析偏好" not in plain_sup

    pref_sup = build_supervisor_human(
        query="看趋势",
        kb_name="retail_demo",
        catalog_summary="{}",
        history=[],
        enabled_mcp_tools=[],
        allow_clarification=True,
        clarification_round=0,
        user_preferences="- 默认时间范围偏好：近30天",
    )
    assert "用户个人分析偏好" in pref_sup
    assert "近30天" in pref_sup

    pref_syn = build_synthesizer_human(
        query="看趋势",
        assumption_note="",
        sql_results=[],
        analytics_summary={},
        mcp_result={},
        user_preferences="- 数值展示单位偏好：万元",
    )
    assert "数值展示单位偏好：万元" in pref_syn


def test_compute_metric_diff_summary():
    prev = [
        {"name": "GMV", "formula_sql": "SUM(gmv)", "description": "成交额", "aliases": []},
        {"name": "旧指标", "formula_sql": "COUNT(*)", "description": "旧", "aliases": []},
    ]
    curr = [
        {"name": "GMV", "formula_sql": "SUM(net_gmv)", "description": "成交额", "aliases": []},
        {"name": "毛利率", "formula_sql": "SUM(p)/SUM(s)", "description": "毛利率", "aliases": []},
    ]
    diff = compute_metric_diff_summary(prev, curr)
    assert "新增 1 项（毛利率）" in diff
    assert "修改 1 项（GMV）" in diff
    assert "移除 1 项（旧指标）" in diff

    same_diff = compute_metric_diff_summary(curr, curr)
    assert "无公式变更" in same_diff
