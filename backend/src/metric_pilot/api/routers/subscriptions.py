"""Endpoints for scheduled report subscriptions and webhook delivery logs."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from metric_pilot.api.dependencies import get_app_settings, get_current_user, get_db_manager
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ReportDeliveryLogModel,
    ReportSubscriptionModel,
    SavedReportModel,
)
from metric_pilot.reports.scheduler import (
    compute_next_run_at,
    execute_subscription_delivery,
    mask_email_recipients,
    mask_webhook_url,
    validate_email_recipients,
    validate_webhook_url,
)
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.crypto import build_secret_box

subscriptions_router = APIRouter(tags=["report-subscriptions"])

ChannelType = Literal["feishu", "dingtalk", "wecom", "webhook", "email"]
ScheduleKind = Literal["daily", "weekly", "interval"]


class CreateSubscriptionRequest(BaseModel):
    """Payload to create a scheduled push subscription for a saved report."""

    name: str = Field(..., min_length=1, max_length=128)
    channel_type: ChannelType = "feishu"
    webhook_url: str = Field(..., min_length=8, max_length=1024)
    secret: str | None = Field(default=None, max_length=512)
    schedule_kind: ScheduleKind = "daily"
    schedule_time: str = Field(default="09:00", max_length=16)
    schedule_weekday: int | None = Field(default=0, ge=0, le=6)
    interval_minutes: int = Field(default=1440, ge=5, le=10080)
    only_on_anomaly: bool = False
    is_enabled: bool = True


class UpdateSubscriptionRequest(BaseModel):
    """Partial update payload for an existing report subscription."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    channel_type: ChannelType | None = None
    webhook_url: str | None = Field(default=None, min_length=8, max_length=1024)
    secret: str | None = Field(default=None, max_length=512)
    clear_secret: bool = False
    schedule_kind: ScheduleKind | None = None
    schedule_time: str | None = Field(default=None, max_length=16)
    schedule_weekday: int | None = Field(default=None, ge=0, le=6)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    only_on_anomaly: bool | None = None
    is_enabled: bool | None = None


def _serialize_sub(row: ReportSubscriptionModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "saved_report_id": row.saved_report_id,
        "name": row.name,
        "channel_type": row.channel_type,
        "webhook_preview": row.webhook_preview,
        "has_secret": bool(row.secret_encrypted),
        "schedule_kind": row.schedule_kind,
        "schedule_time": row.schedule_time,
        "schedule_weekday": row.schedule_weekday,
        "interval_minutes": row.interval_minutes,
        "only_on_anomaly": bool(row.only_on_anomaly),
        "is_enabled": bool(row.is_enabled),
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "last_status": row.last_status,
        "last_error": row.last_error,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


def _check_sub_owner(row: ReportSubscriptionModel | None, user: CurrentUser) -> ReportSubscriptionModel:
    if row is None:
        raise HTTPException(status_code=404, detail="订阅规则不存在")
    if not user.is_admin and row.owner_id != user.id:
        raise HTTPException(status_code=403, detail="无权操作他人的报表订阅")
    return row


@subscriptions_router.get("/api/reports/{report_id}/subscriptions")
async def list_report_subscriptions(
    report_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List scheduled push subscriptions configured for a saved report."""
    async with db_manager.session() as session:
        report_row = await session.get(SavedReportModel, report_id)
        if report_row is None or (not current_user.is_admin and report_row.owner_id != current_user.id):
            raise HTTPException(status_code=404, detail="常用报表不存在")
        rows = (
            await session.execute(
                select(ReportSubscriptionModel)
                .where(ReportSubscriptionModel.saved_report_id == report_id)
                .order_by(desc(ReportSubscriptionModel.created_at))
            )
        ).scalars().all()
        return [_serialize_sub(row) for row in rows]


@subscriptions_router.post("/api/reports/{report_id}/subscriptions", status_code=201)
async def create_report_subscription(
    report_id: str,
    body: CreateSubscriptionRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create a scheduled webhook subscription for a saved report with encrypted credentials."""
    try:
        if body.channel_type == "email":
            safe_url = validate_email_recipients(body.webhook_url)
            preview = mask_email_recipients(safe_url)
        else:
            safe_url = validate_webhook_url(body.webhook_url)
            preview = mask_webhook_url(safe_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    enc_url = secret_box.encrypt(safe_url)
    enc_secret = secret_box.encrypt(body.secret.strip()) if body.secret and body.secret.strip() else None
    next_run = compute_next_run_at(
        body.schedule_kind,
        body.schedule_time,
        body.schedule_weekday,
        body.interval_minutes,
        tz_name=settings.subscription_timezone,
    )

    async with db_manager.session() as session:
        async with session.begin():
            report_row = await session.get(SavedReportModel, report_id)
            if report_row is None or (
                not current_user.is_admin and report_row.owner_id != current_user.id
            ):
                raise HTTPException(status_code=404, detail="常用报表不存在")
            row = ReportSubscriptionModel(
                id=f"sub_{uuid.uuid4().hex[:12]}",
                saved_report_id=report_id,
                owner_id=current_user.id,
                name=body.name.strip(),
                channel_type=body.channel_type,
                webhook_url_encrypted=enc_url,
                webhook_preview=preview,
                secret_encrypted=enc_secret,
                schedule_kind=body.schedule_kind,
                schedule_time=body.schedule_time.strip() or "09:00",
                schedule_weekday=body.schedule_weekday if body.schedule_kind == "weekly" else None,
                interval_minutes=body.interval_minutes,
                only_on_anomaly=body.only_on_anomaly,
                is_enabled=body.is_enabled,
                next_run_at=next_run if body.is_enabled else None,
            )
            session.add(row)
        await session.refresh(row)
        return _serialize_sub(row)


@subscriptions_router.patch("/api/report-subscriptions/{sub_id}")
async def update_report_subscription(
    sub_id: str,
    body: UpdateSubscriptionRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a report subscription schedule, webhook target, or active status."""
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)

    async with db_manager.session() as session:
        async with session.begin():
            row = _check_sub_owner(
                await session.get(ReportSubscriptionModel, sub_id), current_user
            )
            effective_channel = body.channel_type or row.channel_type
            if body.webhook_url is not None:
                try:
                    if effective_channel == "email":
                        safe_target = validate_email_recipients(body.webhook_url)
                        row.webhook_preview = mask_email_recipients(safe_target)
                    else:
                        safe_target = validate_webhook_url(body.webhook_url)
                        row.webhook_preview = mask_webhook_url(safe_target)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                row.webhook_url_encrypted = secret_box.encrypt(safe_target)
            if body.name is not None:
                row.name = body.name.strip()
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
            if body.only_on_anomaly is not None:
                row.only_on_anomaly = body.only_on_anomaly
            if body.is_enabled is not None:
                row.is_enabled = body.is_enabled

            schedule_touched = any(
                val is not None
                for val in (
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
        return _serialize_sub(row)


@subscriptions_router.delete("/api/report-subscriptions/{sub_id}")
async def delete_report_subscription(
    sub_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a report push subscription."""
    async with db_manager.session() as session:
        async with session.begin():
            row = _check_sub_owner(
                await session.get(ReportSubscriptionModel, sub_id), current_user
            )
            await session.delete(row)
    return {"status": "ok"}


@subscriptions_router.post("/api/report-subscriptions/{sub_id}/run")
async def trigger_report_subscription(
    sub_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Execute a zero-LLM report refresh and webhook push immediately."""
    async with db_manager.session() as session:
        _check_sub_owner(await session.get(ReportSubscriptionModel, sub_id), current_user)
    try:
        return await execute_subscription_delivery(
            db_manager, settings, sub_id, trigger="manual"
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@subscriptions_router.get("/api/report-subscriptions/{sub_id}/logs")
async def list_subscription_logs(
    sub_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """Return latest 20 webhook delivery logs for a subscription."""
    async with db_manager.session() as session:
        _check_sub_owner(await session.get(ReportSubscriptionModel, sub_id), current_user)
        rows = (
            await session.execute(
                select(ReportDeliveryLogModel)
                .where(ReportDeliveryLogModel.subscription_id == sub_id)
                .order_by(desc(ReportDeliveryLogModel.created_at))
                .limit(20)
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "subscription_id": r.subscription_id,
                "saved_report_id": r.saved_report_id,
                "trigger": r.trigger,
                "status": r.status,
                "summary_text": r.summary_text,
                "error_message": r.error_message,
                "elapsed_ms": r.elapsed_ms,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]
