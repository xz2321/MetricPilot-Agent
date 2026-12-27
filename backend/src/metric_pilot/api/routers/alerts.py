"""REST endpoints for custom metric threshold alerting rules and event history."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from metric_pilot.api.dependencies import get_app_settings, get_current_user, get_db_manager
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    KnowledgeBaseModel,
    MetricAlertEventModel,
    MetricAlertRuleModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.reports.alerts import execute_metric_alert_check
from metric_pilot.reports.scheduler import (
    compute_next_run_at,
    mask_email_recipients,
    mask_webhook_url,
    validate_email_recipients,
    validate_webhook_url,
)
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

alerts_router = APIRouter(prefix="/api/alerts", tags=["metric-alerts"])

AlertOperator = Literal[">", ">=", "<", "<=", "==", "!="]
AlertSeverity = Literal["critical", "warning", "info"]
AlertChannel = Literal["feishu", "dingtalk", "wecom", "webhook", "email"]
AlertSchedule = Literal["daily", "weekly", "interval"]


class CreateMetricAlertRequest(BaseModel):
    """Payload to create a custom metric threshold alerting rule."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    metric_label: str = Field(default="", max_length=128)
    sql_query: str = Field(..., min_length=6, max_length=10000)
    value_column: str | None = Field(default=None, max_length=128)
    operator: AlertOperator = ">"
    threshold: float
    unit: str = Field(default="", max_length=32)
    severity: AlertSeverity = "warning"
    channel_type: AlertChannel = "feishu"
    target: str = Field(..., min_length=3, max_length=1024)
    secret: str | None = Field(default=None, max_length=512)
    schedule_kind: AlertSchedule = "interval"
    schedule_time: str = Field(default="09:00", max_length=16)
    schedule_weekday: int | None = Field(default=0, ge=0, le=6)
    interval_minutes: int = Field(default=60, ge=5, le=10080)
    cooldown_minutes: int = Field(default=120, ge=0, le=10080)
    is_enabled: bool = True


class UpdateMetricAlertRequest(BaseModel):
    """Partial update payload for a metric alert rule."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    metric_label: str | None = Field(default=None, max_length=128)
    sql_query: str | None = Field(default=None, min_length=6, max_length=10000)
    value_column: str | None = Field(default=None, max_length=128)
    operator: AlertOperator | None = None
    threshold: float | None = None
    unit: str | None = Field(default=None, max_length=32)
    severity: AlertSeverity | None = None
    channel_type: AlertChannel | None = None
    target: str | None = Field(default=None, min_length=3, max_length=1024)
    secret: str | None = Field(default=None, max_length=512)
    clear_secret: bool = False
    schedule_kind: AlertSchedule | None = None
    schedule_time: str | None = Field(default=None, max_length=16)
    schedule_weekday: int | None = Field(default=None, ge=0, le=6)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    cooldown_minutes: int | None = Field(default=None, ge=0, le=10080)
    is_enabled: bool | None = None


def _serialize_rule(
    row: MetricAlertRuleModel,
    *,
    kb_name: str = "",
    unread_count: int = 0,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "knowledge_base_id": row.knowledge_base_id,
        "kb_name": kb_name,
        "name": row.name,
        "metric_label": row.metric_label,
        "sql_query": row.sql_query,
        "value_column": row.value_column,
        "operator": row.operator,
        "threshold": float(row.threshold),
        "unit": row.unit or "",
        "severity": row.severity or "warning",
        "channel_type": row.channel_type,
        "target_preview": row.target_preview,
        "has_secret": bool(row.secret_encrypted),
        "schedule_kind": row.schedule_kind,
        "schedule_time": row.schedule_time,
        "schedule_weekday": row.schedule_weekday,
        "interval_minutes": int(row.interval_minutes or 60),
        "cooldown_minutes": int(row.cooldown_minutes or 0),
        "is_enabled": bool(row.is_enabled),
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "last_triggered_at": row.last_triggered_at.isoformat() if row.last_triggered_at else None,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "last_value": row.last_value,
        "last_status": row.last_status,
        "last_message": row.last_message,
        "unread_count": int(unread_count),
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


def _check_rule_owner(row: MetricAlertRuleModel | None, user: CurrentUser) -> MetricAlertRuleModel:
    if row is None:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    if not user.is_admin and row.owner_id != user.id:
        raise HTTPException(status_code=403, detail="无权操作他人的告警规则")
    return row


@alerts_router.get("/summary")
async def get_metric_alerts_summary(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, int]:
    """Return unread triggered alert count and enabled rule count for the current user."""
    async with db_manager.session() as session:
        rule_stmt = select(MetricAlertRuleModel.id).where(MetricAlertRuleModel.is_enabled.is_(True))
        all_rules_stmt = select(MetricAlertRuleModel.id)
        if not current_user.is_admin:
            rule_stmt = rule_stmt.where(MetricAlertRuleModel.owner_id == current_user.id)
            all_rules_stmt = all_rules_stmt.where(MetricAlertRuleModel.owner_id == current_user.id)
        active_ids = list((await session.execute(rule_stmt)).scalars().all())
        owned_ids = list((await session.execute(all_rules_stmt)).scalars().all())
        unread = 0
        if owned_ids:
            unread = int(
                await session.scalar(
                    select(func.count())
                    .select_from(MetricAlertEventModel)
                    .where(
                        MetricAlertEventModel.rule_id.in_(owned_ids),
                        MetricAlertEventModel.status == "triggered",
                        MetricAlertEventModel.is_acknowledged.is_(False),
                    )
                )
                or 0
            )
    return {"unread_triggered": unread, "active_rules": len(active_ids)}


@alerts_router.get("")
async def list_metric_alerts(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    knowledge_base_id: str | None = Query(default=None, max_length=64),
) -> list[dict[str, Any]]:
    """List metric threshold alert rules owned by the current user (or all for admin)."""
    async with db_manager.session() as session:
        stmt = select(MetricAlertRuleModel).order_by(desc(MetricAlertRuleModel.created_at))
        if not current_user.is_admin:
            stmt = stmt.where(MetricAlertRuleModel.owner_id == current_user.id)
        if knowledge_base_id and knowledge_base_id.strip():
            stmt = stmt.where(MetricAlertRuleModel.knowledge_base_id == knowledge_base_id.strip())
        rows = (await session.execute(stmt)).scalars().all()
        if not rows:
            return []
        kb_ids = list({r.knowledge_base_id for r in rows})
        kb_names = dict(
            (
                await session.execute(
                    select(KnowledgeBaseModel.id, KnowledgeBaseModel.name).where(
                        KnowledgeBaseModel.id.in_(kb_ids)
                    )
                )
            ).all()
        )
        rule_ids = [r.id for r in rows]
        unread_counts = dict(
            (
                await session.execute(
                    select(MetricAlertEventModel.rule_id, func.count())
                    .where(
                        MetricAlertEventModel.rule_id.in_(rule_ids),
                        MetricAlertEventModel.status == "triggered",
                        MetricAlertEventModel.is_acknowledged.is_(False),
                    )
                    .group_by(MetricAlertEventModel.rule_id)
                )
            ).all()
        )
    return [
        _serialize_rule(
            r,
            kb_name=str(kb_names.get(r.knowledge_base_id, "")),
            unread_count=int(unread_counts.get(r.id, 0)),
        )
        for r in rows
    ]


@alerts_router.post("", status_code=201)
async def create_metric_alert(
    body: CreateMetricAlertRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create a scheduled custom metric threshold alert rule after SQL safety validation."""
    try:
        if body.channel_type == "email":
            safe_target = validate_email_recipients(body.target)
            preview = mask_email_recipients(safe_target)
        else:
            safe_target = validate_webhook_url(body.target)
            preview = mask_webhook_url(safe_target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    enc_target = secret_box.encrypt(safe_target)
    enc_secret = (
        secret_box.encrypt(body.secret.strip()) if body.secret and body.secret.strip() else None
    )
    next_run = compute_next_run_at(
        body.schedule_kind,
        body.schedule_time,
        body.schedule_weekday,
        body.interval_minutes,
        tz_name=settings.subscription_timezone,
    )

    async with db_manager.session() as session:
        async with session.begin():
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
            if scope is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            if not can_access_kb(
                scope,
                current_user.id,
                current_user.is_admin,
                user_department_ids=current_user.department_ids,
            ):
                raise HTTPException(status_code=403, detail="无权访问该私有知识库")
            dialect: str = (
                scope.dialect
                if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
                else "postgres"
            )
            try:
                validated = validate_and_rewrite_sql(
                    body.sql_query,
                    dialect=dialect,  # type: ignore[arg-type]
                    allowed_tables=set(scope.allowed_tables),
                    allowed_schema=scope.schema_name,
                    max_rows=50,
                )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"告警 SQL 安全校验未通过：{exc}") from exc

            row = MetricAlertRuleModel(
                id=f"alr_{uuid.uuid4().hex[:12]}",
                knowledge_base_id=body.knowledge_base_id,
                owner_id=current_user.id,
                name=body.name.strip(),
                metric_label=body.metric_label.strip() or body.name.strip(),
                sql_query=validated.sql,
                value_column=(body.value_column or "").strip() or None,
                operator=body.operator,
                threshold=float(body.threshold),
                unit=body.unit.strip(),
                severity=body.severity,
                channel_type=body.channel_type,
                target_encrypted=enc_target,
                target_preview=preview,
                secret_encrypted=enc_secret,
                schedule_kind=body.schedule_kind,
                schedule_time=body.schedule_time.strip() or "09:00",
                schedule_weekday=body.schedule_weekday if body.schedule_kind == "weekly" else None,
                interval_minutes=body.interval_minutes,
                cooldown_minutes=body.cooldown_minutes,
                is_enabled=body.is_enabled,
                next_run_at=next_run if body.is_enabled else None,
            )
            session.add(row)
        await session.refresh(row)
        return _serialize_rule(row, kb_name=scope.name)


@alerts_router.patch("/{rule_id}")
async def update_metric_alert(
    rule_id: str,
    body: UpdateMetricAlertRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a metric threshold alert rule."""
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    async with db_manager.session() as session:
        async with session.begin():
            row = _check_rule_owner(await session.get(MetricAlertRuleModel, rule_id), current_user)
            effective_channel = body.channel_type or row.channel_type
            if body.target is not None:
                try:
                    if effective_channel == "email":
                        safe_target = validate_email_recipients(body.target)
                        row.target_preview = mask_email_recipients(safe_target)
                    else:
                        safe_target = validate_webhook_url(body.target)
                        row.target_preview = mask_webhook_url(safe_target)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                row.target_encrypted = secret_box.encrypt(safe_target)
            if body.sql_query is not None:
                repo = MetadataRepository(session)
                scope = await repo.get_knowledge_base_scope(row.knowledge_base_id)
                if scope is None:
                    raise HTTPException(status_code=404, detail="关联的知识库不存在")
                dialect: str = (
                    scope.dialect
                    if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
                    else "postgres"
                )
                try:
                    validated = validate_and_rewrite_sql(
                        body.sql_query,
                        dialect=dialect,  # type: ignore[arg-type]
                        allowed_tables=set(scope.allowed_tables),
                        allowed_schema=scope.schema_name,
                        max_rows=50,
                    )
                except Exception as exc:
                    raise HTTPException(
                        status_code=400, detail=f"告警 SQL 安全校验未通过：{exc}"
                    ) from exc
                row.sql_query = validated.sql
            if body.name is not None:
                row.name = body.name.strip()
            if body.metric_label is not None:
                row.metric_label = body.metric_label.strip()
            if body.value_column is not None:
                row.value_column = body.value_column.strip() or None
            if body.operator is not None:
                row.operator = body.operator
            if body.threshold is not None:
                row.threshold = float(body.threshold)
            if body.unit is not None:
                row.unit = body.unit.strip()
            if body.severity is not None:
                row.severity = body.severity
            if body.channel_type is not None:
                row.channel_type = body.channel_type
            if body.clear_secret:
                row.secret_encrypted = None
            elif body.secret is not None and body.secret.strip():
                row.secret_encrypted = secret_box.encrypt(body.secret.strip())
            if body.schedule_kind is not None:
                row.schedule_kind = body.schedule_kind
            if body.schedule_time is not None:
                row.schedule_time = body.schedule_time.strip() or "09:00"
            if body.schedule_weekday is not None:
                row.schedule_weekday = body.schedule_weekday
            if body.interval_minutes is not None:
                row.interval_minutes = body.interval_minutes
            if body.cooldown_minutes is not None:
                row.cooldown_minutes = body.cooldown_minutes
            if body.is_enabled is not None:
                row.is_enabled = body.is_enabled

            schedule_touched = any(
                v is not None
                for v in (
                    body.schedule_kind,
                    body.schedule_time,
                    body.schedule_weekday,
                    body.interval_minutes,
                    body.is_enabled,
                )
            )
            if schedule_touched:
                row.next_run_at = (
                    compute_next_run_at(
                        row.schedule_kind,
                        row.schedule_time,
                        row.schedule_weekday,
                        row.interval_minutes,
                        tz_name=settings.subscription_timezone,
                    )
                    if row.is_enabled
                    else None
                )
        await session.refresh(row)
        return _serialize_rule(row)


@alerts_router.delete("/{rule_id}")
async def delete_metric_alert(
    rule_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a metric threshold alert rule and its event history."""
    async with db_manager.session() as session:
        async with session.begin():
            row = _check_rule_owner(await session.get(MetricAlertRuleModel, rule_id), current_user)
            await session.delete(row)
    return {"status": "ok"}


@alerts_router.post("/{rule_id}/run")
async def run_metric_alert_now(
    rule_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Run a metric alert check immediately (bypasses cooldown for live testing)."""
    async with db_manager.session() as session:
        _check_rule_owner(await session.get(MetricAlertRuleModel, rule_id), current_user)
    try:
        return await execute_metric_alert_check(db_manager, settings, rule_id, trigger="manual")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@alerts_router.get("/{rule_id}/events")
async def list_metric_alert_events(
    rule_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List latest 20 execution/trigger events for a metric alert rule."""
    async with db_manager.session() as session:
        _check_rule_owner(await session.get(MetricAlertRuleModel, rule_id), current_user)
        rows = (
            await session.execute(
                select(MetricAlertEventModel)
                .where(MetricAlertEventModel.rule_id == rule_id)
                .order_by(desc(MetricAlertEventModel.created_at))
                .limit(20)
            )
        ).scalars().all()
    return [
        {
            "id": e.id,
            "rule_id": e.rule_id,
            "trigger": e.trigger,
            "status": e.status,
            "observed_value": e.observed_value,
            "threshold": float(e.threshold),
            "operator": e.operator,
            "summary_text": e.summary_text,
            "error_message": e.error_message,
            "is_acknowledged": bool(e.is_acknowledged),
            "elapsed_ms": e.elapsed_ms,
            "created_at": e.created_at.isoformat() if e.created_at else "",
        }
        for e in rows
    ]


@alerts_router.post("/events/{event_id}/ack")
async def acknowledge_metric_alert_event(
    event_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Acknowledge a triggered metric alert event."""
    async with db_manager.session() as session:
        async with session.begin():
            ev = await session.get(MetricAlertEventModel, event_id)
            if ev is None:
                raise HTTPException(status_code=404, detail="告警事件不存在")
            _check_rule_owner(
                await session.get(MetricAlertRuleModel, ev.rule_id), current_user
            )
            ev.is_acknowledged = True
            ev.acknowledged_by = current_user.id
    return {"status": "ok"}
