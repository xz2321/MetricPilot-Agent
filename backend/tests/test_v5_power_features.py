"""Tests for v5 power features: Word/PPT export, SMTP email push, pin-card, section management, and inline SQL."""

import base64
import io
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from PIL import Image

from metric_pilot.api.routers.reports import (
    PinCardRequest,
    ReportExportRequest,
    ReportExportSection,
    RunCustomSqlRequest,
    UpdateReportSectionsRequest,
    pin_card_to_report,
    run_custom_sql,
    update_report_sections,
)
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    KnowledgeBaseModel,
    ReportSubscriptionModel,
    SavedReportModel,
)
from metric_pilot.reports.exporters import (
    build_report_docx,
    build_report_pptx,
    decode_chart_png,
)
from metric_pilot.reports.scheduler import (
    build_email_html,
    execute_subscription_delivery,
    mask_email_recipients,
    validate_email_recipients,
)
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box


def _make_sample_png_data_url() -> str:
    img = Image.new("RGB", (320, 180), color=(79, 70, 229))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def test_decode_chart_png_validation() -> None:
    valid = _make_sample_png_data_url()
    raw = decode_chart_png(valid)
    assert raw is not None and raw.startswith(b"\x89PNG\r\n\x1a\n")
    assert decode_chart_png("data:image/svg+xml;base64,PHN2Zz4=") is None
    assert decode_chart_png("not-a-data-url") is None
    assert decode_chart_png(None) is None


def test_build_report_docx_and_pptx_embed_chart_images() -> None:
    png_url = _make_sample_png_data_url()
    req = ReportExportRequest(
        title="2025 Q4 经营汇报",
        subtitle="全渠道核心指标复盘",
        kb_name="零售演示库",
        generated_at="2026-12-27",
        executive_summary="全渠道销售额环比提升 12.4%，线上渠道贡献主要增量。",
        key_findings=["天猫旗舰店 GMV 增长最快", "智能穿戴毛利率维持 51%"],
        recommendations=["加大短视频渠道投放", "优化高退货 SKU 详情页"],
        sections=[
            ReportExportSection(
                id="sec_kpi",
                title="核心指标概览",
                kind="kpi",
                kpis=[{"label": "总 GMV", "value": "166.7 万"}],
            ),
            ReportExportSection(
                id="sec_trend",
                title="月度趋势图",
                kind="chart",
                columns=["month", "gmv"],
                rows=[{"month": "2025-01", "gmv": 100}, {"month": "2025-02", "gmv": 120}],
            ),
        ],
        chart_images={"sec_trend": png_url},
    )

    docx_bytes = build_report_docx(req)
    assert len(docx_bytes) > 1000
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        names = zf.namelist()
        assert "word/document.xml" in names
        assert any(n.startswith("word/media/") and n.endswith(".png") for n in names)

    pptx_bytes = build_report_pptx(req)
    assert len(pptx_bytes) > 1000
    with zipfile.ZipFile(io.BytesIO(pptx_bytes)) as zf:
        names = zf.namelist()
        assert "ppt/slides/slide1.xml" in names
        assert "ppt/slides/slide4.xml" in names
        assert any(n.startswith("ppt/media/") and n.endswith(".png") for n in names)


def test_email_validators_and_html_builder() -> None:
    assert (
        validate_email_recipients("CEO@Company.com; ops@company.com, ceo@company.com")
        == "CEO@Company.com, ops@company.com"
    )
    with pytest.raises(ValueError):
        validate_email_recipients("not-an-email")
    with pytest.raises(ValueError):
        validate_email_recipients("a@b.com\r\nBcc:evil@x.com")

    assert mask_email_recipients("alice@company.com, bob@company.com") == "a***@company.com (+1)"
    html_out = build_email_html(
        "每日经营早报 <测试>",
        "- **GMV**：`100万`\n\n[📊 查看交互式完整看板（只读快照）](https://bi.example.com/?share=xyz)",
        share_url="https://bi.example.com/?share=xyz",
    )
    assert "&lt;测试&gt;" in html_out
    assert "<strong>GMV</strong>" in html_out
    assert "https://bi.example.com/?share=xyz" in html_out
    assert "查看交互式完整看板" in html_out


@pytest.mark.asyncio
async def test_execute_subscription_delivery_email_channel() -> None:
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-box-012345",
        jwt_secret_key="test-jwt-secret-key-0123456789abcdef",
        public_base_url="https://bi.example.org",
        subscription_attach_share_link=True,
        smtp_host="smtp.example.org",
        smtp_port=465,
    )
    box = build_secret_box(settings.app_secret_key)
    sub = ReportSubscriptionModel(
        id="sub_mail",
        saved_report_id="rpt_1",
        owner_id=None,
        name="管理层邮件早报",
        channel_type="email",
        webhook_url_encrypted=box.encrypt("ceo@example.org"),
        webhook_preview="c***@example.org",
        secret_encrypted=None,
        schedule_kind="daily",
        schedule_time="08:30",
        schedule_weekday=None,
        interval_minutes=1440,
        only_on_anomaly=False,
        is_enabled=True,
    )
    report_row = SavedReportModel(
        id="rpt_1",
        knowledge_base_id="kb_1",
        owner_id=None,
        title="经营日报",
        subtitle="",
        scope_note="",
        report_json={"kb_name": "零售库", "sections": []},
        last_refreshed_at=datetime.now(timezone.utc),
    )
    fake_scope = SimpleNamespace(id="kb_1", name="零售库")

    class FakeSession:
        async def get(self, model: object, obj_id: object):
            if model is ReportSubscriptionModel and obj_id == "sub_mail":
                return sub
            if model is SavedReportModel and obj_id == "rpt_1":
                return report_row
            return None

        def add(self, _obj: object) -> None:
            pass

        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    send_mock = AsyncMock()
    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=fake_scope))
    with (
        patch("metric_pilot.reports.scheduler.MetadataRepository", return_value=fake_repo),
        patch("metric_pilot.reports.scheduler.refresh_saved_report_sections", AsyncMock(return_value=[])),
        patch("metric_pilot.reports.scheduler._send_smtp_email", send_mock),
    ):
        res = await execute_subscription_delivery(
            FakeDb(),  # type: ignore[arg-type]
            settings,
            "sub_mail",
            trigger="manual",
        )
    assert res["status"] == "ok"
    send_mock.assert_awaited_once()
    call_args = send_mock.call_args.args
    assert call_args[1] == "ceo@example.org"
    assert res["share_url"] in call_args[4]


@pytest.mark.asyncio
async def test_pin_card_and_update_sections_and_run_sql_guardrail() -> None:
    user = CurrentUser(id="usr_1", username="alice", display_name="Alice", role="user")
    kb = KnowledgeBaseModel(id="kb_1", datasource_id="ds_1", name="零售库", description="")
    now = datetime.now(timezone.utc)
    store: dict[str, SavedReportModel] = {}

    class FakeSession:
        async def get(self, model: object, obj_id: object):
            if model is KnowledgeBaseModel and obj_id == "kb_1":
                return kb
            if model is SavedReportModel:
                return store.get(str(obj_id))
            return None

        def add(self, obj: object) -> None:
            if isinstance(obj, SavedReportModel):
                obj.created_at = now
                obj.updated_at = now
                store[obj.id] = obj

        async def refresh(self, obj: object) -> None:
            if isinstance(obj, SavedReportModel) and not obj.created_at:
                obj.created_at = now
                obj.updated_at = now

        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    scope = SimpleNamespace(
        id="kb_1",
        name="零售库",
        owner_id="usr_1",
        visibility="private",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=["fact_orders"],
        department_ids=[],
    )
    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=scope))

    with patch("metric_pilot.api.routers.reports.MetadataRepository", return_value=fake_repo):
        # 1. Create new custom dashboard via pin-card
        created = await pin_card_to_report(
            PinCardRequest(
                knowledge_base_id="kb_1",
                new_report_title="我的自定义看板",
                card_title="GMV 走势",
                sql="SELECT 1 AS gmv",
                columns=["gmv"],
                rows=[{"gmv": 100}],
            ),
            FakeDb(),  # type: ignore[arg-type]
            user,
        )
        assert created.report["title"] == "我的自定义看板"
        assert len(created.report["sections"]) == 1

        # 2. Append second card
        appended = await pin_card_to_report(
            PinCardRequest(
                knowledge_base_id="kb_1",
                saved_report_id=created.id,
                card_title="渠道分布",
                sql="SELECT 2 AS orders",
                columns=["orders"],
                rows=[{"orders": 20}],
            ),
            FakeDb(),  # type: ignore[arg-type]
            user,
        )
        secs = appended.report["sections"]
        assert len(secs) == 2

        # 3. Reorder sections via PATCH /{report_id}/sections
        reordered = await update_report_sections(
            created.id,
            UpdateReportSectionsRequest(sections=[secs[1], secs[0]]),
            FakeDb(),  # type: ignore[arg-type]
            user,
        )
        assert reordered.report["sections"][0]["title"] == "渠道分布"

        # 4. Run custom SQL rejects DDL/DML
        with patch(
            "metric_pilot.api.routers.reports.load_user_kb_policies",
            AsyncMock(return_value=([], [])),
        ):
            with pytest.raises(HTTPException) as exc:
                await run_custom_sql(
                    RunCustomSqlRequest(
                        knowledge_base_id="kb_1",
                        sql="DROP TABLE fact_orders",
                    ),
                    FakeDb(),  # type: ignore[arg-type]
                    Settings(),
                    user,
                )
            assert exc.value.status_code == 400
            assert "SQL 安全校验未通过" in str(exc.value.detail)
