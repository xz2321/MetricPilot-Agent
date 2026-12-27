"""Custom metric threshold alerting engine with RLS/masking and cooldown anti-spam."""

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select

from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    format_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    MetricAlertEventModel,
    MetricAlertRuleModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.reports.scheduler import (
    _post_webhook,
    _send_smtp_email,
    build_email_html,
    build_webhook_request,
    compute_next_run_at,
    validate_email_recipients,
    validate_webhook_url,
)
from metric_pilot.security.crypto import build_secret_box
from metric_pilot.security.data_policy import (
    MaskRule,
    PolicyEnforcedQueryExecutor,
    RlsRule,
    load_user_kb_policies,
)
from metric_pilot.security.sql_guard import validate_and_rewrite_sql
from metric_pilot.tools.time_tools import format_current_time_context

logger = get_logger(__name__)

VALID_OPERATORS = frozenset({">", ">=", "<", "<=", "==", "!="})
OPERATOR_LABELS = {
    ">": "大于",
    ">=": "大于等于",
    "<": "小于",
    "<=": "小于等于",
    "==": "等于",
    "!=": "不等于",
}
_SEVERITY_LABELS = {"critical": "严重", "warning": "警告", "info": "提示"}


def evaluate_threshold(value: float, operator: str, threshold: float) -> bool:
    """Return True when observed metric value breaches the configured threshold rule."""
    if operator == ">":
        return value > threshold
    if operator == ">=":
        return value >= threshold
    if operator == "<":
        return value < threshold
    if operator == "<=":
        return value <= threshold
    if operator == "==":
        return abs(value - threshold) <= 1e-9
    if operator == "!=":
        return abs(value - threshold) > 1e-9
    raise ValueError(f"不支持的比较运算符：{operator}")


def _to_float_or_none(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float, Decimal)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "").rstrip("%")
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def extract_numeric_scalar(
    columns: list[str],
    rows: list[dict[str, Any]],
    value_column: str | None = None,
) -> tuple[float, str]:
    """Extract a single numeric metric value from the first returned row."""
    if not rows:
        raise ValueError("告警 SQL 未返回任何数据行")
    row0 = rows[0]
    target_col = (value_column or "").strip()
    if target_col:
        matched_key = next(
            (k for k in row0.keys() if k.lower() == target_col.lower()),
            None,
        )
        if matched_key is None:
            raise ValueError(f"告警 SQL 结果中未找到指定字段：{target_col}")
        parsed = _to_float_or_none(row0.get(matched_key))
        if parsed is None:
            raise ValueError(f"指定字段「{matched_key}」的值不是数字：{row0.get(matched_key)!r}")
        return parsed, matched_key

    ordered_cols = list(columns) if columns else list(row0.keys())
    for col in ordered_cols:
        parsed = _to_float_or_none(row0.get(col))
        if parsed is not None:
            return parsed, col
    raise ValueError("告警 SQL 首行结果中未检测到可用于阈值比较的数字字段")


def _fmt_num(val: float, unit: str = "") -> str:
    if abs(val - round(val)) < 1e-6:
        text = f"{int(round(val)):,}"
    else:
        text = f"{val:,.2f}".rstrip("0").rstrip(".")
    return f"{text}{unit}" if unit else text


def format_alert_markdown(
    *,
    rule_name: str,
    kb_name: str,
    metric_label: str,
    observed_value: float,
    operator: str,
    threshold: float,
    unit: str,
    severity: str,
    elapsed_ms: int,
) -> tuple[str, str]:
    """Format a concise Chinese alert notification message."""
    op_label = OPERATOR_LABELS.get(operator, operator)
    sev_label = _SEVERITY_LABELS.get(severity, severity)
    val_str = _fmt_num(observed_value, unit)
    thr_str = _fmt_num(threshold, unit)
    short_summary = f"当前值 {val_str} {operator} 阈值 {thr_str}"
    md_lines = [
        f"**告警级别**：{sev_label}  |  **知识库**：{kb_name or '未命名'}  |  **检测耗时**：{elapsed_ms / 1000:.2f}s",
        f"**检测时间**：{format_current_time_context()}",
        "",
        f"- **规则名称**：{rule_name}",
        f"- **监控指标**：{metric_label or rule_name}",
        f"- **当前数值**：`{val_str}`",
        f"- **触发条件**：{op_label} `{thr_str}`",
        "",
        "请及时登录 MetricPilot 排查原因。",
    ]
    return "\n".join(md_lines), short_summary


async def execute_metric_alert_check(
    db_manager: DatabaseManager,
    settings: Settings,
    rule_id: str,
    *,
    trigger: str = "scheduled",
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Execute one metric threshold alert SQL check and push notification on breach."""
    started = time.perf_counter()
    now = datetime.now(timezone.utc)
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)

    owner_access_error: str | None = None
    rls_rules: list[RlsRule] = []
    mask_rules: list[MaskRule] = []

    async with db_manager.session() as session:
        rule = await session.get(MetricAlertRuleModel, rule_id)
        if rule is None:
            raise LookupError("告警规则不存在")
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(rule.knowledge_base_id)
        if scope is None:
            raise LookupError("关联的知识库不存在")

        owner_id = rule.owner_id
        if owner_id:
            try:
                owner_user = await session.get(UserModel, owner_id)
            except Exception:
                owner_user = None
            if owner_user is not None:
                if not bool(owner_user.is_active):
                    owner_access_error = "规则创建人账号已禁用，已拒绝检测"
                else:
                    try:
                        dept_ids = list(
                            (
                                await session.execute(
                                    select(UserDepartmentModel.department_id).where(
                                        UserDepartmentModel.user_id == owner_user.id
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                    except Exception:
                        dept_ids = []
                    owner_is_admin = owner_user.role == "admin"
                    if not can_access_kb(
                        scope,
                        owner_user.id,
                        owner_is_admin,
                        user_department_ids=dept_ids,
                    ):
                        owner_access_error = "规则创建人已失去该知识库访问权限"
                    else:
                        try:
                            rls_rules, mask_rules = await load_user_kb_policies(
                                session,
                                scope.id,
                                user_id=owner_user.id,
                                is_admin=owner_is_admin,
                                user_department_ids=dept_ids,
                            )
                        except Exception as pol_exc:
                            logger.debug("alert_policy_load_skipped", error=str(pol_exc))

        meta = {
            "id": rule.id,
            "knowledge_base_id": rule.knowledge_base_id,
            "name": rule.name,
            "metric_label": rule.metric_label,
            "sql_query": rule.sql_query,
            "value_column": rule.value_column,
            "operator": rule.operator,
            "threshold": float(rule.threshold),
            "unit": rule.unit or "",
            "severity": rule.severity or "warning",
            "channel_type": rule.channel_type,
            "target_encrypted": rule.target_encrypted,
            "secret_encrypted": rule.secret_encrypted,
            "schedule_kind": rule.schedule_kind,
            "schedule_time": rule.schedule_time,
            "schedule_weekday": rule.schedule_weekday,
            "interval_minutes": int(rule.interval_minutes or 60),
            "cooldown_minutes": int(rule.cooldown_minutes or 0),
            "last_triggered_at": rule.last_triggered_at,
        }

    status = "ok"
    observed_value: float | None = None
    error_message: str | None = None
    summary_text = ""
    triggered_now = False

    try:
        if owner_access_error:
            raise PermissionError(owner_access_error)
        dialect: str = (
            scope.dialect
            if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
            else "postgres"
        )
        validated = validate_and_rewrite_sql(
            meta["sql_query"],
            dialect=dialect,  # type: ignore[arg-type]
            allowed_tables=set(scope.allowed_tables),
            allowed_schema=scope.schema_name,
            max_rows=50,
        )
        async with db_manager.session() as dw_session:
            executor: Any = resolve_query_executor(scope, dw_session, settings)
            if rls_rules or mask_rules:
                executor = PolicyEnforcedQueryExecutor(
                    executor,
                    dialect=dialect,
                    rls_rules=rls_rules,
                    mask_rules=mask_rules,
                )
            exec_res = await executor.execute(
                validated.sql,
                effective_limit=validated.effective_limit,
                check_truncation=validated.check_truncation,
            )
        cols = list(exec_res.get("columns") or [])
        rows = list(exec_res.get("rows") or [])
        observed_value, _ = extract_numeric_scalar(cols, rows, meta["value_column"])
        breached = evaluate_threshold(observed_value, meta["operator"], meta["threshold"])
        val_str = _fmt_num(observed_value, meta["unit"])
        thr_str = _fmt_num(meta["threshold"], meta["unit"])
        elapsed_so_far = max(1, int((time.perf_counter() - started) * 1000))

        if not breached:
            status = "ok"
            summary_text = f"指标正常：当前值 {val_str}（阈值条件 {meta['operator']} {thr_str}）"
        else:
            last_trig = meta["last_triggered_at"]
            if last_trig is not None and last_trig.tzinfo is None:
                last_trig = last_trig.replace(tzinfo=timezone.utc)
            in_cooldown = (
                trigger == "scheduled"
                and meta["cooldown_minutes"] > 0
                and last_trig is not None
                and (now - last_trig) < timedelta(minutes=meta["cooldown_minutes"])
            )
            if in_cooldown:
                status = "cooldown"
                summary_text = (
                    f"已越界（当前值 {val_str} {meta['operator']} {thr_str}），"
                    f"冷却期 {meta['cooldown_minutes']} 分钟内已静默防刷屏"
                )
            else:
                target_raw = secret_box.decrypt(meta["target_encrypted"])
                md_body, short_summary = format_alert_markdown(
                    rule_name=meta["name"],
                    kb_name=scope.name,
                    metric_label=meta["metric_label"],
                    observed_value=observed_value,
                    operator=meta["operator"],
                    threshold=meta["threshold"],
                    unit=meta["unit"],
                    severity=meta["severity"],
                    elapsed_ms=elapsed_so_far,
                )
                alert_title = f"【指标告警】{meta['name']}"
                if meta["channel_type"] == "email":
                    recipients = validate_email_recipients(target_raw)
                    html_body = build_email_html(alert_title, md_body, share_url=None)
                    await _send_smtp_email(
                        settings,
                        recipients,
                        f"[MetricPilot 告警] {meta['name']}",
                        md_body,
                        html_body,
                    )
                else:
                    validate_webhook_url(target_raw)
                    plain_secret = (
                        secret_box.decrypt(meta["secret_encrypted"])
                        if meta["secret_encrypted"]
                        else None
                    )
                    target_url, payload, headers = build_webhook_request(
                        meta["channel_type"],
                        target_raw,
                        alert_title,
                        md_body,
                        secret=plain_secret,
                    )
                    await _post_webhook(
                        meta["channel_type"],
                        target_url,
                        payload,
                        headers,
                        http_client=http_client,
                        max_retries=getattr(settings, "webhook_max_retries", 3),
                        retry_base_seconds=getattr(settings, "webhook_retry_base_seconds", 1.0),
                    )
                status = "triggered"
                triggered_now = True
                summary_text = f"已触发告警并推送：{short_summary}"
    except Exception as exc:
        status = "error"
        if isinstance(exc, ExternalDbFriendlyError):
            error_message = exc.user_message
        elif is_external_db_connection_error(exc):
            error_message = format_external_db_error(exc, dialect=scope.dialect, operation="执行指标告警")
        else:
            error_message = str(exc)[:500]
        summary_text = f"检测失败：{error_message}"
        logger.warning("metric_alert_check_failed", rule_id=rule_id, error=error_message)

    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    next_run = compute_next_run_at(
        meta["schedule_kind"],
        meta["schedule_time"],
        meta["schedule_weekday"],
        meta["interval_minutes"],
        now=now,
        tz_name=settings.subscription_timezone,
    )
    event_id = f"ale_{uuid.uuid4().hex[:16]}"
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(MetricAlertRuleModel, rule_id)
            if row is not None:
                row.last_checked_at = now
                row.next_run_at = next_run
                row.last_value = observed_value
                row.last_status = status
                row.last_message = summary_text
                if triggered_now:
                    row.last_triggered_at = now
            session.add(
                MetricAlertEventModel(
                    id=event_id,
                    rule_id=rule_id,
                    knowledge_base_id=meta["knowledge_base_id"],
                    trigger=trigger,
                    status=status,
                    observed_value=observed_value,
                    threshold=meta["threshold"],
                    operator=meta["operator"],
                    summary_text=summary_text,
                    error_message=error_message,
                    is_acknowledged=status != "triggered",
                    elapsed_ms=elapsed_ms,
                )
            )

    return {
        "id": event_id,
        "rule_id": rule_id,
        "trigger": trigger,
        "status": status,
        "observed_value": observed_value,
        "threshold": meta["threshold"],
        "operator": meta["operator"],
        "summary_text": summary_text,
        "error_message": error_message,
        "elapsed_ms": elapsed_ms,
        "last_checked_at": now.isoformat(),
        "next_run_at": next_run.isoformat(),
    }


async def run_due_metric_alerts_once(db_manager: DatabaseManager, settings: Settings) -> None:
    """Poll due metric alert rules safely across HA worker replicas using SKIP LOCKED."""
    now = datetime.now(timezone.utc)
    claimed_ids: list[str] = []
    async with db_manager.session() as session:
        async with session.begin():
            rows = (
                await session.execute(
                    select(MetricAlertRuleModel)
                    .where(
                        MetricAlertRuleModel.is_enabled.is_(True),
                        MetricAlertRuleModel.next_run_at.is_not(None),
                        MetricAlertRuleModel.next_run_at <= now,
                    )
                    .with_for_update(skip_locked=True)
                    .limit(20)
                )
            ).scalars().all()
            for rule in rows:
                rule.next_run_at = compute_next_run_at(
                    rule.schedule_kind,
                    rule.schedule_time,
                    rule.schedule_weekday,
                    rule.interval_minutes,
                    now=now,
                    tz_name=settings.subscription_timezone,
                )
                claimed_ids.append(rule.id)

    if not claimed_ids:
        return
    sem = asyncio.Semaphore(3)

    async def _run_one(rid: str) -> None:
        async with sem:
            try:
                await execute_metric_alert_check(db_manager, settings, rid, trigger="scheduled")
            except Exception as exc:
                logger.warning("metric_alert_dispatch_error", rule_id=rid, error=str(exc))

    await asyncio.gather(*(_run_one(rid) for rid in claimed_ids))
