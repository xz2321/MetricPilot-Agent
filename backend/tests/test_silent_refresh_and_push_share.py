"""Tests for scheduled push read-only dashboard share link attachments."""

import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from metric_pilot.config.settings import Settings
from metric_pilot.db.models import ReportShareModel, ReportSubscriptionModel, SavedReportModel
from metric_pilot.reports.scheduler import (
    _create_delivery_share_link,
    build_webhook_request,
    execute_subscription_delivery,
    format_report_digest,
)
from metric_pilot.security.crypto import build_secret_box


def test_format_report_digest_includes_share_link_when_provided() -> None:
    share_url = "https://bi.example.com/?share=tok123"
    md_with_link, _ = format_report_digest(
        title="每日经营早报",
        kb_name="零售演示库",
        sections=[{"kind": "kpi", "status": "done", "kpis": [{"label": "GMV", "value": "100万"}]}],
        anomalies=[],
        refresh_diff=None,
        elapsed_ms=320,
        share_url=share_url,
    )
    assert share_url in md_with_link
    assert "查看交互式完整看板" in md_with_link

    md_without_link, _ = format_report_digest(
        title="每日经营早报",
        kb_name="零售演示库",
        sections=[{"kind": "kpi", "status": "done", "kpis": [{"label": "GMV", "value": "100万"}]}],
        anomalies=[],
        refresh_diff=None,
        elapsed_ms=320,
    )
    assert "查看交互式完整看板" not in md_without_link


def test_build_webhook_request_attaches_share_url_per_channel() -> None:
    share_url = "https://bi.example.com/?share=abc_xyz"
    md_body = f"摘要内容\n\n[📊 查看交互式完整看板（只读快照）]({share_url})"

    # Feishu interactive card adds a primary action button linking to share_url
    _, feishu_payload, _ = build_webhook_request(
        "feishu",
        "https://open.feishu.cn/open-apis/bot/v2/hook/test",
        "经营周报",
        md_body,
        share_url=share_url,
    )
    elements = feishu_payload["card"]["elements"]
    action_blocks = [el for el in elements if el.get("tag") == "action"]
    assert len(action_blocks) == 1
    btn = action_blocks[0]["actions"][0]
    assert btn["type"] == "primary"
    assert btn["url"] == share_url

    # DingTalk & WeCom carry the Markdown link in message text
    _, dt_payload, _ = build_webhook_request(
        "dingtalk",
        "https://oapi.dingtalk.com/robot/send?access_token=abc",
        "经营周报",
        md_body,
        share_url=share_url,
    )
    assert share_url in dt_payload["markdown"]["text"]

    _, wc_payload, _ = build_webhook_request(
        "wecom",
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc",
        "经营周报",
        md_body,
        share_url=share_url,
    )
    assert share_url in wc_payload["markdown"]["content"]

    # Generic webhook includes share_url and signs the exact payload
    secret = "my-hmac-secret"
    _, wh_payload, wh_headers = build_webhook_request(
        "webhook",
        "https://example.com/hook",
        "经营周报",
        md_body,
        secret=secret,
        share_url=share_url,
    )
    assert wh_payload["share_url"] == share_url
    raw_bytes = json.dumps(wh_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    expected_sig = hmac.new(secret.encode("utf-8"), raw_bytes, digestmod=hashlib.sha256).hexdigest()
    assert wh_headers["X-MetricPilot-Signature"] == expected_sig


@pytest.mark.asyncio
async def test_create_delivery_share_link_strips_sql_and_respects_public_base_url() -> None:
    added: list[object] = []

    class FakeSession:
        def add(self, obj: object) -> None:
            added.append(obj)

        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    settings = Settings(
        public_base_url="https://dash.company.com/",
        sso_frontend_redirect_url="http://localhost:5173/",
        subscription_attach_share_link=True,
        subscription_share_expire_days=7,
        subscription_share_hide_sql=True,
    )
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    url = await _create_delivery_share_link(
        FakeDb(),  # type: ignore[arg-type]
        settings,
        saved_report_id="rpt_1",
        owner_id="usr_1",
        title="月度营收看板",
        report_snapshot={
            "saved_report_id": "rpt_1",
            "title": "月度营收看板",
            "sections": [
                {"id": "s1", "title": "总览", "sql": "SELECT 1", "base_sql": "SELECT 1", "rows": []}
            ],
        },
        now=now,
    )
    assert url is not None
    assert url.startswith("https://dash.company.com/?share=")
    assert len(added) == 1
    share = added[0]
    assert isinstance(share, ReportShareModel)
    assert share.hide_sql is True
    assert "saved_report_id" not in share.snapshot_json
    assert "sql" not in share.snapshot_json["sections"][0]
    assert "base_sql" not in share.snapshot_json["sections"][0]
    assert share.expires_at is not None

    disabled = Settings(subscription_attach_share_link=False, public_base_url="https://dash.company.com")
    assert (
        await _create_delivery_share_link(
            FakeDb(),  # type: ignore[arg-type]
            disabled,
            saved_report_id="rpt_1",
            owner_id="usr_1",
            title="月度营收看板",
            report_snapshot={},
            now=now,
        )
        is None
    )


@pytest.mark.asyncio
async def test_execute_subscription_delivery_attaches_and_returns_share_url() -> None:
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-box-012345",
        jwt_secret_key="test-jwt-secret-key-0123456789abcdef",
        public_base_url="https://bi.example.org",
        subscription_attach_share_link=True,
        subscription_share_expire_days=7,
        subscription_share_hide_sql=True,
        webhook_max_retries=1,
        webhook_retry_base_seconds=0.0,
    )
    box = build_secret_box(settings.app_secret_key)
    sub = ReportSubscriptionModel(
        id="sub_1",
        saved_report_id="rpt_1",
        owner_id=None,
        name="早报推送",
        channel_type="webhook",
        webhook_url_encrypted=box.encrypt("http://localhost:9999/hook"),
        webhook_preview="http://localhost:9999/...",
        secret_encrypted=None,
        schedule_kind="daily",
        schedule_time="09:00",
        schedule_weekday=None,
        interval_minutes=1440,
        only_on_anomaly=False,
        is_enabled=True,
    )
    report_row = SavedReportModel(
        id="rpt_1",
        knowledge_base_id="kb_1",
        owner_id=None,
        title="销售日报",
        subtitle="",
        scope_note="",
        report_json={
            "kb_name": "零售库",
            "sections": [
                {
                    "id": "sec_1",
                    "kind": "kpi",
                    "status": "done",
                    "sql": "SELECT 42 AS gmv",
                    "kpis": [{"label": "GMV", "value": "42"}],
                }
            ],
        },
        last_refreshed_at=datetime.now(timezone.utc),
    )
    fake_scope = SimpleNamespace(id="kb_1", name="零售库")
    added: list[object] = []

    class FakeSession:
        async def get(self, model: object, obj_id: object):
            if model is ReportSubscriptionModel and obj_id == "sub_1":
                return sub
            if model is SavedReportModel and obj_id == "rpt_1":
                return report_row
            return None

        def add(self, obj: object) -> None:
            added.append(obj)

        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    captured_payloads: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True})

    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=fake_scope))
    refreshed_secs = [
        {
            "id": "sec_1",
            "kind": "kpi",
            "status": "done",
            "sql": "SELECT 42 AS gmv",
            "kpis": [{"label": "GMV", "value": "42"}],
        }
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with (
            patch("metric_pilot.reports.scheduler.MetadataRepository", return_value=fake_repo),
            patch(
                "metric_pilot.reports.scheduler.refresh_saved_report_sections",
                AsyncMock(return_value=refreshed_secs),
            ),
            patch("metric_pilot.reports.scheduler.validate_webhook_url", side_effect=lambda u: u),
        ):
            res = await execute_subscription_delivery(
                FakeDb(),  # type: ignore[arg-type]
                settings,
                "sub_1",
                trigger="manual",
                http_client=client,
            )

    assert res["status"] == "ok"
    assert res["share_url"] is not None
    assert res["share_url"].startswith("https://bi.example.org/?share=")
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["share_url"] == res["share_url"]
    assert res["share_url"] in captured_payloads[0]["markdown"]
    shares = [obj for obj in added if isinstance(obj, ReportShareModel)]
    assert len(shares) == 1
    assert "sql" not in shares[0].snapshot_json["sections"][0]
