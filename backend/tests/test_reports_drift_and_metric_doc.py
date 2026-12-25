"""Tests for global report filters, expiring share links, drift alerts, and metric doc extraction."""

import io
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from metric_pilot.api.dependencies import get_current_user, get_db_manager
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.drift import build_drift_summary, record_drift_alert_if_needed
from metric_pilot.db.models import ReportShareModel, SavedReportModel, SchemaDriftAlertModel
from metric_pilot.db.repositories import KnowledgeBaseScope
from metric_pilot.ingestion.metric_doc_extractor import (
    extract_candidate_metrics_from_text,
    extract_text_from_document,
)
from metric_pilot.reports.filters import apply_report_filters_to_sql
from metric_pilot.security.auth import CurrentUser


class _FakeScalars:
    def __init__(self, items):
        self._items = list(items)

    def all(self):
        return list(self._items)


class _FakeResult:
    def __init__(self, items=None):
        self._items = list(items or [])

    def scalars(self):
        return _FakeScalars(self._items)

    def scalar_one_or_none(self):
        return self._items[0] if self._items else None


class _FakeSession:
    def __init__(self, objects: dict, query_handler=None):
        self._objects = objects
        self._query_handler = query_handler
        self.added = []

    async def get(self, model, pk):
        return self._objects.get((model, pk))

    async def execute(self, stmt):
        if self._query_handler:
            return self._query_handler(stmt)
        return _FakeResult([])

    def add(self, obj):
        self.added.append(obj)
        pk = getattr(obj, "id", None)
        if pk is not None:
            self._objects[(type(obj), pk)] = obj
        if isinstance(obj, ReportShareModel):
            self._objects[("token", obj.token)] = obj

    async def refresh(self, obj):
        return obj

    @asynccontextmanager
    async def begin(self):
        yield self


class _FakeDbManager:
    def __init__(self, objects: dict, query_handler=None):
        self.objects = objects
        self.query_handler = query_handler
        self.sessions: list[_FakeSession] = []

    @asynccontextmanager
    async def session(self):
        s = _FakeSession(self.objects, self.query_handler)
        self.sessions.append(s)
        yield s


def test_apply_report_filters_to_sql_ast():
    table_cols = {
        "fact_orders": {"order_date", "channel", "gmv"},
        "dim_notes": {"note_id", "content"},
    }
    rewritten, applied = apply_report_filters_to_sql(
        "SELECT channel, SUM(gmv) AS total_gmv FROM fact_orders WHERE gmv > 0 GROUP BY channel",
        dialect="postgres",
        table_columns=table_cols,
        date_start="2025-01-01",
        date_end="2025-01-31",
        dimension_filters=[{"column": "channel", "value": "天猫"}],
    )
    assert applied is True
    assert "2025-01-01" in rewritten
    assert "2025-01-31" in rewritten
    assert "天猫" in rewritten

    # Table without matching columns is untouched
    same_sql, applied_none = apply_report_filters_to_sql(
        "SELECT content FROM dim_notes LIMIT 10",
        dialect="postgres",
        table_columns=table_cols,
        date_start="2025-01-01",
        dimension_filters=[{"column": "channel", "value": "天猫"}],
    )
    assert applied_none is False
    assert "2025-01-01" not in same_sql

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        apply_report_filters_to_sql(
            "SELECT * FROM fact_orders",
            dialect="postgres",
            table_columns=table_cols,
            date_start="2025-01-01' OR 1=1--",
        )


def test_report_share_lifecycle_hide_sql_public_view_and_expiry():
    owner = CurrentUser(id="u_1", username="owner", display_name="Owner", role="user")
    report = SavedReportModel(
        id="rep_share_1",
        knowledge_base_id="kb_1",
        owner_id="u_1",
        title="Q1 经营复盘",
        subtitle="",
        scope_note="",
        report_json={
            "title": "Q1 经营复盘",
            "sections": [{"id": "s1", "title": "总览", "sql": "SELECT SUM(gmv) FROM fact_orders"}],
        },
        last_refreshed_at=datetime.now(timezone.utc),
    )
    objects: dict = {(SavedReportModel, "rep_share_1"): report}

    def qhandler(stmt):
        s = str(stmt)
        if "report_shares" in s:
            for k, v in objects.items():
                if isinstance(k, tuple) and k[0] == "token":
                    # Return matching token
                    if str(v.token) in str(stmt.compile().params.values()):
                        return _FakeResult([v])
        return _FakeResult([])

    db_mgr = _FakeDbManager(objects, query_handler=qhandler)
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_db_manager] = lambda: db_mgr

    with TestClient(app) as client:
        r_create = client.post(
            "/api/reports/rep_share_1/share",
            json={"expires_in_days": 7, "hide_sql": True},
        )
        assert r_create.status_code == 201
        created = r_create.json()
        token = created["token"]
        share_id = created["id"]

        # Public view works without auth override
        app.dependency_overrides.pop(get_current_user, None)
        r_pub = client.get(f"/api/reports/shared/{token}")
        assert r_pub.status_code == 200
        pub_data = r_pub.json()
        assert pub_data["view_count"] == 1
        assert "sql" not in pub_data["report"]["sections"][0]

        # Revoke and confirm 410
        app.dependency_overrides[get_current_user] = lambda: owner
        r_rev = client.delete(f"/api/reports/shares/{share_id}")
        assert r_rev.status_code == 200
        r_gone = client.get(f"/api/reports/shared/{token}")
        assert r_gone.status_code == 410

        # Expired link returns 410
        share_obj = objects[(ReportShareModel, share_id)]
        share_obj.is_revoked = False
        share_obj.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        r_exp = client.get(f"/api/reports/shared/{token}")
        assert r_exp.status_code == 410


@pytest.mark.asyncio
async def test_drift_alert_deduplication_and_ack():
    drift_report = {
        "has_drift": True,
        "knowledge_base_name": "电商数仓",
        "missing_tables": ["dim_old"],
        "removed_columns": [{"table": "fact_orders", "column": "coupon_amt", "expected_type": "numeric"}],
        "type_changed_columns": [],
        "added_columns": [],
    }
    severity, summary = build_drift_summary(drift_report)
    assert severity == "high"
    assert "缺失表" in summary

    alerts_store: list[SchemaDriftAlertModel] = []

    def qhandler(stmt):
        if "schema_drift_alerts" in str(stmt):
            unread = [a for a in alerts_store if not a.is_acknowledged]
            return _FakeResult(unread)
        return _FakeResult([])

    db_mgr = _FakeDbManager({}, query_handler=qhandler)
    settings = Settings(app_secret_key="test", schema_drift_webhook_url="")

    first = await record_drift_alert_if_needed(db_mgr, settings, "kb_1", drift_report)
    assert first is not None and first["deduped"] is False
    alerts_store.extend(
        o for s in db_mgr.sessions for o in s.added if isinstance(o, SchemaDriftAlertModel)
    )
    second = await record_drift_alert_if_needed(db_mgr, settings, "kb_1", drift_report)
    assert second is not None and second["deduped"] is True

    # Ack endpoint marks alert acknowledged
    alert_obj = alerts_store[0]
    db_mgr.objects[(SchemaDriftAlertModel, alert_obj.id)] = alert_obj
    app = create_app()
    admin = CurrentUser(id="adm_1", username="admin", display_name="Admin", role="admin")
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_db_manager] = lambda: db_mgr
    scope = KnowledgeBaseScope(
        id="kb_1",
        name="电商数仓",
        description="",
        datasource_id="ext_1",
        datasource_kind="external_db",
        dialect="postgres",
        schema_name="public",
        allowed_tables={"fact_orders"},
        owner_id="adm_1",
        visibility="public",
    )
    with (
        TestClient(app) as client,
        patch("metric_pilot.api.routers.knowledge_bases.MetadataRepository") as mock_repo_cls,
    ):
        mock_repo_cls.return_value.get_knowledge_base_scope = AsyncMock(return_value=scope)
        r_ack = client.post(f"/api/knowledge-bases/drift-alerts/{alert_obj.id}/ack")
        assert r_ack.status_code == 200
        assert alert_obj.is_acknowledged is True


def _build_minimal_docx(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


@pytest.mark.asyncio
async def test_metric_doc_extraction_md_and_docx_heuristic():
    md_text = (
        "## 成交总额 GMV\n"
        "- 定义：已支付订单金额总和\n"
        "- 公式：SUM(gmv)\n"
        "- 同义词：交易额, 销售额\n"
        "- 注意：排除测试订单\n"
        "## 退款率\n"
        "- 公式：SUM(refund_amt) / NULLIF(SUM(gmv), 0)\n"
    )
    parsed_md = extract_text_from_document("metrics.md", md_text.encode("utf-8"))
    candidates = await extract_candidate_metrics_from_text(parsed_md, {"tables": []}, llm=None)
    assert len(candidates) == 2
    assert candidates[0]["sql_expression"] == "SUM(gmv)"
    assert "交易额" in candidates[0]["synonyms"]

    docx_bytes = _build_minimal_docx(["## 客单价", "公式：SUM(gmv) / COUNT(DISTINCT order_id)"])
    parsed_docx = extract_text_from_document("spec.docx", docx_bytes)
    assert "客单价" in parsed_docx

    with pytest.raises(ValueError, match="不支持的文档格式"):
        extract_text_from_document("bad.exe", b"abc")
