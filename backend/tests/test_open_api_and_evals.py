"""Tests for Open API key hashing, ChatOps payload formatting, and eval dataset discovery."""

import json

from metric_pilot.api.routers.open_api import (
    extract_chatops_query,
    format_chatops_reply,
    hash_api_key,
)
from metric_pilot.evals.service import _estimate_numeric_faithfulness, list_available_datasets


def test_hash_api_key_deterministic():
    h1 = hash_api_key("mp_sk_abc123")
    h2 = hash_api_key("mp_sk_abc123")
    assert h1 == h2
    assert len(h1) == 64
    assert h1 != hash_api_key("mp_sk_other")


def test_chatops_extract_and_format():
    feishu_payload = {
        "event": {
            "message": {
                "content": json.dumps({"text": "@_user_1 帮我查看2025年3月GMV"})
            }
        }
    }
    assert extract_chatops_query("feishu", feishu_payload) == "帮我查看2025年3月GMV"

    ding_payload = {"text": {"content": "@MetricPilot 各渠道毛利率对比"}}
    assert extract_chatops_query("dingtalk", ding_payload) == "各渠道毛利率对比"

    wecom_payload = {"text": {"content": "@机器人 最近7天订单数"}}
    assert extract_chatops_query("wecom", wecom_payload) == "最近7天订单数"

    sample_result = {"answer": "总GMV为 12,345.00 元", "elapsed_ms": 1500}
    feishu_reply = format_chatops_reply("feishu", "零售库", "看GMV", sample_result)
    assert feishu_reply["msg_type"] == "interactive"
    assert feishu_reply["card"]["elements"][0]["content"] == "总GMV为 12,345.00 元"

    ding_reply = format_chatops_reply("dingtalk", "零售库", "看GMV", sample_result)
    assert ding_reply["msgtype"] == "markdown"
    assert "总GMV为 12,345.00 元" in ding_reply["markdown"]["text"]

    wecom_reply = format_chatops_reply("wecom", "零售库", "看GMV", sample_result)
    assert wecom_reply["msgtype"] == "markdown"
    assert "1.5s" in wecom_reply["markdown"]["content"]


def test_eval_datasets_discovery_and_faithfulness():
    datasets = list_available_datasets()
    assert len(datasets) >= 1
    assert all(d["name"].endswith(".json") and d["total_cases"] > 0 for d in datasets)
    assert not any(d["name"].endswith("_report.json") for d in datasets)

    score = _estimate_numeric_faithfulness(
        "2025年GMV为 12345.67，订单数为 890。",
        [{"gmv": 12345.67, "orders": 890}],
    )
    assert score == 1.0

    partial = _estimate_numeric_faithfulness(
        "2025年GMV为 12345.67，虚构值为 999999。",
        [{"gmv": 12345.67}],
    )
    assert partial == 0.5
