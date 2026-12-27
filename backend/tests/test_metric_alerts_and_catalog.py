"""Tests for custom metric threshold alerting rules, cooldown, and catalog enrichment."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from metric_pilot.api.routers.alerts import CreateMetricAlertRequest, create_metric_alert
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    ColumnMetaModel,
    MetricAlertEventModel,
    MetricAlertRuleModel,
    MetricMetaModel,
    TableMetaModel,
)
from metric_pilot.db.repositories import MetadataRepository
from metric_pilot.reports.alerts import (
    evaluate_threshold,
    execute_metric_alert_check,
    extract_numeric_scalar,
    format_alert_markdown,
)
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box


def test_evaluate_threshold_all_operators() -> None:
    assert evaluate_threshold(16.0, ">", 15.0) is True
    assert evaluate_threshold(15.0, ">", 15.0) is False
    assert evaluate_threshold(15.0, ">=", 15.0) is True
    assert evaluate_threshold(14.9, "<", 15.0) is True
    assert evaluate_threshold(15.0, "<=", 15.0) is True
    assert evaluate_threshold(15.0, "==", 15.0) is True
    assert evaluate_threshold(15.1, "!=", 15.0) is True
    with pytest.raises(ValueError):
        evaluate_threshold(1.0, "~=", 1.0)


def test_extract_numeric_scalar_cases() -> None:
    val, col = extract_numeric_scalar(["label", "refund_rate"], [{"label": "抖音", "refund_rate": "18.5%"}])
    assert val == pytest.approx(18.5)
    assert col == "refund_rate"

    val2, col2 = extract_numeric_scalar(["a", "b"], [{"a": 1, "b": 42}], value_column="b")
    assert val2 == pytest.approx(42.0)
    assert col2 == "b"

    with pytest.raises(ValueError):
        extract_numeric_scalar(["a"], [])
    with pytest.raises(ValueError):
        extract_numeric_scalar(["name"], [{"name": "文本"}])


def test_format_alert_markdown() -> None:
    md, summary = format_alert_markdown(
        rule_name="退款率超标",
        kb_name="零售库",
        metric_label="退款率",
        observed_value=18.4,
        operator=">",
        threshold=15.0,
        unit="%",
        severity="critical",
        elapsed_ms=250,
    )
    assert "严重" in md
    assert "18.4%" in md
    assert "18.4% > 阈值 15%" in summary


@pytest.mark.asyncio
async def test_execute_metric_alert_check_trigger_cooldown_and_manual_bypass() -> None:
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-box-012345",
        jwt_secret_key="test-jwt-secret-key-0123456789abcdef",
        webhook_max_retries=1,
        webhook_retry_base_seconds=0.0,
    )
    box = build_secret_box(settings.app_secret_key)
    rule = MetricAlertRuleModel(
        id="alr_1",
        knowledge_base_id="kb_1",
        owner_id=None,
        name="退款率预警",
        metric_label="退款率",
        sql_query="SELECT 20.5 AS refund_rate FROM fact_orders",
        value_column="refund_rate",
        operator=">",
        threshold=15.0,
        unit="%",
        severity="critical",
        channel_type="webhook",
        target_encrypted=box.encrypt("http://localhost:9999/hook"),
        target_preview="http://localhost:9999/...",
        secret_encrypted=None,
        schedule_kind="interval",
        schedule_time="09:00",
        schedule_weekday=None,
        interval_minutes=60,
        cooldown_minutes=120,
        is_enabled=True,
        last_triggered_at=None,
    )
    scope = SimpleNamespace(
        id="kb_1",
        name="零售库",
        owner_id=None,
        visibility="public",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=["fact_orders"],
        department_ids=[],
    )
    events: list[MetricAlertEventModel] = []

    class FakeSession:
        async def get(self, model: object, obj_id: object):
            if model is MetricAlertRuleModel and obj_id == "alr_1":
                return rule
            return None

        def add(self, obj: object) -> None:
            if isinstance(obj, MetricAlertEventModel):
                events.append(obj)

        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=scope))
    fake_executor = SimpleNamespace(
        execute=AsyncMock(
            return_value={
                "columns": ["refund_rate"],
                "rows": [{"refund_rate": 20.5}],
                "row_count": 1,
                "truncated": False,
            }
        )
    )
    post_mock = AsyncMock(return_value=1)

    with (
        patch("metric_pilot.reports.alerts.MetadataRepository", return_value=fake_repo),
        patch("metric_pilot.reports.alerts.resolve_query_executor", return_value=fake_executor),
        patch("metric_pilot.reports.alerts.validate_webhook_url", side_effect=lambda u: u),
        patch("metric_pilot.reports.alerts._post_webhook", post_mock),
    ):
        # 1. Breach triggers push
        res1 = await execute_metric_alert_check(FakeDb(), settings, "alr_1", trigger="scheduled")  # type: ignore[arg-type]
        assert res1["status"] == "triggered"
        assert res1["observed_value"] == pytest.approx(20.5)
        assert post_mock.await_count == 1
        assert rule.last_triggered_at is not None

        # 2. Scheduled breach inside cooldown suppresses duplicate notification
        rule.last_triggered_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        res2 = await execute_metric_alert_check(FakeDb(), settings, "alr_1", trigger="scheduled")  # type: ignore[arg-type]
        assert res2["status"] == "cooldown"
        assert post_mock.await_count == 1

        # 3. Manual trigger bypasses cooldown
        res3 = await execute_metric_alert_check(FakeDb(), settings, "alr_1", trigger="manual")  # type: ignore[arg-type]
        assert res3["status"] == "triggered"
        assert post_mock.await_count == 2

        # 4. Below threshold -> ok, no notification
        fake_executor.execute = AsyncMock(
            return_value={"columns": ["refund_rate"], "rows": [{"refund_rate": 8.0}], "row_count": 1}
        )
        res4 = await execute_metric_alert_check(FakeDb(), settings, "alr_1", trigger="scheduled")  # type: ignore[arg-type]
        assert res4["status"] == "ok"
        assert post_mock.await_count == 2
        assert len(events) == 4


@pytest.mark.asyncio
async def test_create_metric_alert_blocks_ddl_sql() -> None:
    user = CurrentUser(id="usr_1", username="alice", display_name="Alice", role="user")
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

    class FakeSession:
        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=scope))
    with patch("metric_pilot.api.routers.alerts.MetadataRepository", return_value=fake_repo):
        with pytest.raises(HTTPException) as exc:
            await create_metric_alert(
                CreateMetricAlertRequest(
                    knowledge_base_id="kb_1",
                    name="恶意SQL测试",
                    sql_query="DROP TABLE fact_orders",
                    operator=">",
                    threshold=10,
                    channel_type="email",
                    target="ops@example.org",
                ),
                FakeDb(),  # type: ignore[arg-type]
                Settings(app_secret_key="test-secret-key-for-fernet-box-012345"),
                user,
            )
        assert exc.value.status_code == 400
        assert "SQL 安全校验未通过" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_catalog_uses_column_sample_values_without_attribute_error() -> None:
    tbl = TableMetaModel(
        id="tbl_1",
        knowledge_base_id="kb_1",
        name="fact_orders",
        role="fact",
        description="订单表",
        row_count=100,
    )
    col = ColumnMetaModel(
        id="col_1",
        knowledge_base_id="kb_1",
        table_id="tbl_1",
        name="channel",
        data_type="text",
        role="dimension",
        description="销售渠道",
        aliases=["渠道"],
        sample_values=["天猫", "抖音", 123],
    )
    metric = MetricMetaModel(
        id="met_1",
        knowledge_base_id="kb_1",
        name="GMV",
        aliases=["成交总额"],
        description="总成交金额",
        formula_sql="SUM(gmv)",
        dependent_columns=["fact_orders.gmv"],
        is_default=True,
    )
    scope = SimpleNamespace(
        id="kb_1",
        name="零售库",
        description="",
        dialect="postgres",
    )

    execute_results = iter(
        [
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [tbl])),
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [metric])),
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [col])),
        ]
    )

    class FakeSession:
        async def execute(self, _stmt: object):
            return next(execute_results)

    repo = MetadataRepository(FakeSession())  # type: ignore[arg-type]
    repo.get_knowledge_base_scope = AsyncMock(return_value=scope)  # type: ignore[method-assign]
    catalog = await repo.get_knowledge_base_catalog("kb_1")
    assert catalog is not None
    assert catalog["tables"][0]["columns"][0]["enum_values"] == ["天猫", "抖音", "123"]
    assert catalog["metrics"][0]["dependent_columns"] == ["fact_orders.gmv"]
