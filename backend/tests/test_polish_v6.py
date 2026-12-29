"""Tests for polish v6: ChatOps auth verification, eval upload, KB auto-route, and EXPLAIN parser."""

import base64
import hashlib
import hmac
import json
import time

import pytest

from metric_pilot.agents.sql_agent import _parse_json_object
from metric_pilot.api.routers.knowledge_bases import score_kb_for_query
from metric_pilot.api.routers.open_api import verify_dingtalk_signature, verify_feishu_token
from metric_pilot.api.routers.reports import _unescape_llm_text, parse_explain_diagnostics
from metric_pilot.evals.service import save_uploaded_dataset


def test_verify_feishu_token():
    assert verify_feishu_token({}, "") is True
    assert verify_feishu_token({"header": {"token": "sec123"}}, "sec123") is True
    assert verify_feishu_token({"token": "sec123"}, "sec123") is True
    assert verify_feishu_token({"header": {"token": "wrong"}}, "sec123") is False
    assert verify_feishu_token({}, "sec123") is False


def test_verify_dingtalk_signature():
    secret = "SEC_TEST_KEY"
    now_ms = int(time.time() * 1000)
    ts = str(now_ms)
    msg = f"{ts}\n{secret}".encode()
    valid_sig = base64.b64encode(hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()).decode("utf-8")

    assert verify_dingtalk_signature(ts, valid_sig, secret, now_ms=now_ms) is True
    assert verify_dingtalk_signature(ts, "bad_sig", secret, now_ms=now_ms) is False
    old_ts = str(now_ms - 7_200_000)
    assert verify_dingtalk_signature(old_ts, valid_sig, secret, now_ms=now_ms) is False
    assert verify_dingtalk_signature("", "", "") is True


def test_score_kb_for_query_routes_across_industries():
    erp_catalog = {
        "name": "供应链与 ERP 运营数据",
        "description": "采购单、库存周转、供应商准时交付率与不良率",
        "metrics": [{"name": "准时交付率", "aliases": ["OTD"], "description": "按期到货采购单占比"}],
        "tables": [{"name": "fact_purchase_orders", "description": "采购订单明细", "columns": []}],
    }
    saas_catalog = {
        "name": "B2B SaaS 订阅与留存数据",
        "description": "MRR、ARR、NRR、流失率与客户健康分",
        "metrics": [{"name": "流失MRR", "aliases": ["Churn MRR"], "description": "退订客户月经常性收入"}],
        "tables": [{"name": "fact_subscriptions", "description": "订阅记录", "columns": []}],
    }
    erp_score, erp_hits = score_kb_for_query("Q3 供应链供应商准时交付率为什么下降？", erp_catalog)
    saas_score, _ = score_kb_for_query("Q3 供应链供应商准时交付率为什么下降？", saas_catalog)
    assert erp_score > saas_score
    assert erp_score >= 3.0
    assert any("准时交付率" in h for h in erp_hits)

    s_score, _ = score_kb_for_query("上个月 SaaS 流失MRR 最高的行业", saas_catalog)
    e_score, _ = score_kb_for_query("上个月 SaaS 流失MRR 最高的行业", erp_catalog)
    assert s_score > e_score


def test_parse_explain_diagnostics_postgres_json():
    pg_plan = [
        {
            "Plan": {
                "Node Type": "Seq Scan",
                "Relation Name": "fact_orders",
                "Plan Rows": 2500,
                "Total Cost": 128.45,
            }
        }
    ]
    diag = parse_explain_diagnostics("postgres", [{"QUERY PLAN": json.dumps(pg_plan)}])
    assert diag["has_seq_scan"] is True
    assert diag["estimated_rows"] == 2500
    assert diag["estimated_cost"] == 128.45
    assert any("fact_orders" in w for w in diag["warnings"])


def test_save_uploaded_dataset_validation():
    with pytest.raises(ValueError, match="json"):
        save_uploaded_dataset("bad.txt", b"hello")
    with pytest.raises(ValueError, match="query"):
        save_uploaded_dataset("empty.json", json.dumps({"cases": [{"foo": "bar"}]}).encode("utf-8"))


def test_parse_json_object_handles_trailing_extra_data():
    raw_trailing = '{"explanation":"ok","tips":["t1"],"suggested_sql":""} 补充说明：{示例}'
    parsed = _parse_json_object(raw_trailing)
    assert parsed["explanation"] == "ok"
    assert parsed["tips"] == ["t1"]

    raw_dual = '{"explanation":"first","tips":[],"suggested_sql":"SELECT 1"}\n{"explanation":"second"}'
    parsed_dual = _parse_json_object(raw_dual)
    assert parsed_dual["explanation"] == "first"
    assert parsed_dual["suggested_sql"] == "SELECT 1"


def test_unescape_llm_text():
    raw = "说明：\\n\\n1. SELECT *\\n2. FROM t\\t-- 注释"
    out = _unescape_llm_text(raw)
    assert "\\n" not in out
    assert "\n\n1. SELECT *\n2. FROM t  -- 注释" in out
