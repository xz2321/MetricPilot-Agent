"""Scheduled report subscription engine with SSRF-hardened webhook delivery."""

import asyncio
import base64
import hashlib
import hmac
import html
import ipaddress
import json
import re
import secrets
import smtplib
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from metric_pilot.analytics.diagnostics import (
    compute_diagnosis_diff,
    scan_deterministic_anomalies,
)
from metric_pilot.api.routers.reports import refresh_saved_report_sections
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ReportDeliveryLogModel,
    ReportShareModel,
    ReportSubscriptionModel,
    SavedReportModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.security.crypto import build_secret_box
from metric_pilot.security.data_policy import MaskRule, RlsRule, load_user_kb_policies
from metric_pilot.tools.time_tools import format_current_time_context

logger = get_logger(__name__)

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email_recipients(raw: str) -> str:
    """Validate and normalize comma/semicolon-separated SMTP recipient addresses."""
    if not raw or "\r" in raw or "\n" in raw:
        raise ValueError("收件人邮箱格式无效（不能包含换行符）")
    parts = [p.strip() for p in re.split(r"[,;]+", raw) if p.strip()]
    unique: list[str] = []
    seen: set[str] = set()
    for addr in parts:
        lower = addr.lower()
        if not _EMAIL_RE.match(addr):
            raise ValueError(f"邮箱格式不正确：{addr}")
        if lower not in seen:
            seen.add(lower)
            unique.append(addr)
    if not unique:
        raise ValueError("请填写至少一个有效的收件人邮箱")
    if len(unique) > 20:
        raise ValueError("单条邮件订阅最多支持 20 个收件人")
    return ", ".join(unique)


def mask_email_recipients(raw: str) -> str:
    """Mask recipient email addresses for safe UI display."""
    parts = [p.strip() for p in re.split(r"[,;]+", raw or "") if p.strip()]
    if not parts:
        return "***"
    first = parts[0]
    if "@" in first:
        local, domain = first.split("@", 1)
        masked = f"{local[:1]}***@{domain}"
    else:
        masked = "***"
    return f"{masked} (+{len(parts) - 1})" if len(parts) > 1 else masked


def build_email_html(title: str, markdown_body: str, share_url: str | None = None) -> str:
    """Render a clean HTML email digest with escaped text and optional dashboard button."""
    safe_title = html.escape(title or "MetricPilot 报表推送")
    lines_html: list[str] = []
    for raw_line in (markdown_body or "").splitlines():
        line = raw_line.strip()
        if not line:
            lines_html.append("<div style='height:8px'></div>")
            continue
        if line.startswith("[📊") and share_url and share_url in line:
            continue
        escaped = html.escape(line)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(
            r"`([^`]+)`",
            r"<code style='background:#f1f5f9;padding:1px 4px;border-radius:4px;font-family:monospace'>\1</code>",
            escaped,
        )
        if escaped.startswith("- "):
            lines_html.append(f"<div style='padding-left:14px;margin:3px 0'>• {escaped[2:]}</div>")
        else:
            lines_html.append(f"<div style='margin:3px 0'>{escaped}</div>")
    cta_html = ""
    if share_url:
        safe_url = html.escape(share_url, quote=True)
        cta_html = (
            "<div style='margin-top:20px'>"
            f"<a href='{safe_url}' style='display:inline-block;background:#4f46e5;color:#ffffff;"
            "text-decoration:none;font-weight:600;font-size:13px;padding:10px 18px;border-radius:8px'>"
            "查看交互式完整看板（只读快照）</a></div>"
        )
    body_block = "\n".join(lines_html)
    return (
        "<!DOCTYPE html><html><body style='margin:0;padding:24px;background:#f8fafc;"
        "font-family:-apple-system,BlinkMacSystemFont,Segoe UI,PingFang SC,sans-serif;color:#1e293b'>"
        "<div style='max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
        "border-radius:12px;overflow:hidden'>"
        "<div style='background:#4f46e5;color:#ffffff;padding:18px 22px'>"
        f"<div style='font-size:18px;font-weight:700'>📊 {safe_title}</div>"
        "<div style='font-size:12px;color:#e0e7ff;margin-top:4px'>MetricPilot · 自动定时报表推送</div>"
        "</div>"
        f"<div style='padding:20px 22px;font-size:13px;line-height:1.65'>{body_block}{cta_html}</div>"
        "<div style='padding:12px 22px;background:#f8fafc;border-top:1px solid #e2e8f0;"
        "font-size:11px;color:#94a3b8'>此邮件由 MetricPilot 定时任务自动发送，请勿直接回复。</div>"
        "</div></body></html>"
    )


async def _send_smtp_email(
    settings: Settings,
    recipients_csv: str,
    subject: str,
    plain_body: str,
    html_body: str,
) -> None:
    """Send a multipart plain/HTML digest email using configured SMTP settings."""
    host = (getattr(settings, "smtp_host", "") or "").strip()
    if not host:
        raise RuntimeError("未配置 SMTP_HOST，请在 .env 中配置邮件服务器参数")
    port = int(getattr(settings, "smtp_port", 465) or 465)
    username = (getattr(settings, "smtp_username", "") or "").strip()
    password = getattr(settings, "smtp_password", "") or ""
    from_addr = (getattr(settings, "smtp_from_email", "") or username or "metricpilot@localhost").strip()
    use_ssl = bool(getattr(settings, "smtp_use_ssl", True))
    use_tls = bool(getattr(settings, "smtp_use_tls", False))

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = recipients_csv
    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    def _deliver() -> None:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=20) as client:
                if username and password:
                    client.login(username, password)
                client.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as client:
                if use_tls:
                    client.starttls()
                if username and password:
                    client.login(username, password)
                client.send_message(msg)

    await asyncio.to_thread(_deliver)
_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata.internal", "metadata"})
_ALWAYS_BLOCKED_NETS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("0.0.0.0/32"),
    ipaddress.ip_network("::/128"),
)


def _get_tz(tz_name: str) -> timezone | ZoneInfo:
    try:
        return ZoneInfo(tz_name or "Asia/Shanghai")
    except Exception:
        return timezone(timedelta(hours=8))


def validate_webhook_url(url: str, *, allow_localhost_http: bool = True) -> str:
    """Validate a webhook URL against SSRF, cloud metadata, and transport security rules."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Webhook 地址不能为空")

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("仅支持有效的 HTTP 或 HTTPS Webhook 地址")
    if parsed.username or parsed.password:
        raise ValueError("请勿在 Webhook URL 中内嵌账号或密码")

    host = parsed.hostname.lower().strip("[]").rstrip(".")
    if host in _METADATA_HOSTS:
        raise ValueError("禁止向云元数据服务发送 Webhook")

    if host in _LOCAL_HOSTS:
        if parsed.scheme == "http" and not allow_localhost_http:
            raise ValueError("当前策略不允许使用 HTTP 推送到本机地址")
        return cleaned

    if parsed.scheme != "https":
        raise ValueError("远程 Webhook 必须使用 HTTPS；HTTP 仅限本机测试")

    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if any(ip_literal in net for net in _ALWAYS_BLOCKED_NETS) or not ip_literal.is_global:
            raise ValueError("禁止向私有网络、回环或云元数据地址发送 Webhook")
        return cleaned

    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析 Webhook 域名: {host}") from exc

    addresses = {item[4][0].split("%", 1)[0] for item in infos if item[4]}
    if not addresses:
        raise ValueError(f"未能解析到有效 IP 地址: {host}")
    for addr in addresses:
        ip_val = ipaddress.ip_address(addr)
        if any(ip_val in net for net in _ALWAYS_BLOCKED_NETS) or not ip_val.is_global:
            raise ValueError("Webhook 域名解析到私有网络或受限地址，已拦截")
    return cleaned


def mask_webhook_url(url: str) -> str:
    """Mask webhook token/path details for safe display in the UI."""
    try:
        parsed = urlparse((url or "").strip())
        if not parsed.hostname:
            return "***"
        path = parsed.path or ""
        tail = path[-4:] if len(path) > 8 else ""
        head = path[:12] if len(path) > 12 else path
        suffix = f"{head}...{tail}" if tail else head
        return f"{parsed.scheme}://{parsed.netloc}{suffix}"
    except Exception:
        return "***"


def _parse_hhmm(schedule_time: str) -> tuple[int, int]:
    raw = (schedule_time or "09:00").strip()
    parts = raw.split(":", 1)
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return 9, 0
    hour = max(0, min(23, hour))
    minute = max(0, min(59, minute))
    return hour, minute


def compute_next_run_at(
    schedule_kind: str,
    schedule_time: str = "09:00",
    schedule_weekday: int | None = None,
    interval_minutes: int = 1440,
    *,
    now: datetime | None = None,
    tz_name: str = "Asia/Shanghai",
) -> datetime:
    """Compute the next UTC execution timestamp for daily, weekly, or interval schedules."""
    base_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if schedule_kind == "interval":
        minutes = max(5, int(interval_minutes or 60))
        return base_utc + timedelta(minutes=minutes)

    local_tz = _get_tz(tz_name)
    local_now = base_utc.astimezone(local_tz)
    hour, minute = _parse_hhmm(schedule_time)
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if schedule_kind == "weekly":
        target_wd = int(schedule_weekday) if schedule_weekday is not None else 0
        target_wd = max(0, min(6, target_wd))
        days_ahead = (target_wd - local_now.weekday()) % 7
        candidate = candidate + timedelta(days=days_ahead)
        if candidate <= local_now:
            candidate = candidate + timedelta(days=7)
        return candidate.astimezone(timezone.utc)

    # Default: daily
    if candidate <= local_now:
        candidate = candidate + timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _resolve_public_base_url(settings: Settings) -> str:
    """Resolve external web UI base URL for clickable dashboard share links."""
    raw = getattr(settings, "public_base_url", "") or getattr(
        settings, "sso_frontend_redirect_url", ""
    )
    return str(raw or "").strip().rstrip("/")


async def _create_delivery_share_link(
    db_manager: DatabaseManager,
    settings: Settings,
    *,
    saved_report_id: str,
    owner_id: str | None,
    title: str,
    report_snapshot: dict[str, Any],
    now: datetime,
) -> str | None:
    """Persist a read-only expiring dashboard snapshot and return its share URL."""
    if not bool(getattr(settings, "subscription_attach_share_link", True)):
        return None
    base_url = _resolve_public_base_url(settings)
    if not base_url:
        return None

    hide_sql = bool(getattr(settings, "subscription_share_hide_sql", True))
    snapshot = dict(report_snapshot or {})
    snapshot.pop("saved_report_id", None)
    if hide_sql:
        clean_secs: list[dict[str, Any]] = []
        for sec in snapshot.get("sections") or []:
            s_copy = dict(sec)
            s_copy.pop("sql", None)
            s_copy.pop("base_sql", None)
            clean_secs.append(s_copy)
        snapshot["sections"] = clean_secs

    expire_days = int(getattr(settings, "subscription_share_expire_days", 7) or 0)
    expires_at = now + timedelta(days=expire_days) if expire_days > 0 else None
    share = ReportShareModel(
        id=f"shr_{uuid.uuid4().hex[:12]}",
        token=secrets.token_urlsafe(24),
        saved_report_id=saved_report_id,
        owner_id=owner_id,
        title=title,
        hide_sql=hide_sql,
        snapshot_json=snapshot,
        expires_at=expires_at,
        is_revoked=False,
        view_count=0,
    )
    try:
        async with db_manager.session() as session:
            async with session.begin():
                session.add(share)
    except Exception as exc:
        logger.warning(
            "subscription_share_link_failed",
            saved_report_id=saved_report_id,
            error=str(exc),
        )
        return None
    return f"{base_url}/?share={share.token}"


def format_report_digest(
    *,
    title: str,
    kb_name: str,
    sections: list[dict[str, Any]],
    anomalies: list[str],
    refresh_diff: dict[str, Any] | None,
    elapsed_ms: int,
    share_url: str | None = None,
) -> tuple[str, str]:
    """Format a compact Chinese Markdown report digest suitable for IM group bots."""
    now_text = format_current_time_context()
    lines: list[str] = [
        f"**知识库**：{kb_name or '未命名'}  |  **刷新时间**：{now_text}  |  **零模型刷新**：{elapsed_ms / 1000:.2f}s",
        "",
    ]

    delta_map: dict[str, dict[str, Any]] = {}
    for d in (refresh_diff or {}).get("kpi_deltas") or []:
        label = str(d.get("label") or d.get("key") or "")
        if label:
            delta_map[label] = d

    kpi_items: list[str] = []
    for sec in sections:
        if sec.get("kind") == "kpi":
            for item in (sec.get("kpis") or [])[:6]:
                label = str(item.get("label") or item.get("key") or "")
                val = str(item.get("value") or "")
                delta = delta_map.get(label)
                delta_str = ""
                if delta and delta.get("pct_change") is not None:
                    pct = float(delta["pct_change"])
                    arrow = "↑" if pct > 0 else ("↓" if pct < 0 else "→")
                    delta_str = f"（{arrow} {abs(pct):.1f}%）"
                kpi_items.append(f"- **{label}**：`{val}`{delta_str}")
    if kpi_items:
        lines.append("**核心指标快照**")
        lines.extend(kpi_items)
        lines.append("")

    new_anoms = list((refresh_diff or {}).get("new_anomalies") or [])
    active_anoms = list(anomalies or [])
    if new_anoms:
        lines.append(f"**新增异动预警（{len(new_anoms)} 条）**")
        for item in new_anoms[:5]:
            lines.append(f"- {str(item).replace('`', '')}")
        lines.append("")
    elif active_anoms:
        lines.append(f"**活跃异动信号（{len(active_anoms)} 条）**")
        for item in active_anoms[:5]:
            lines.append(f"- {str(item).replace('`', '')}")
        lines.append("")

    ok_cards = sum(1 for s in sections if s.get("status") == "done")
    err_cards = sum(1 for s in sections if s.get("status") == "error")
    summary_line = f"共刷新 **{len(sections)}** 张分析卡片（成功 {ok_cards}，失败 {err_cards}）。"
    lines.append(summary_line)
    if share_url:
        lines.append("")
        lines.append(f"[📊 查看交互式完整看板（只读快照）]({share_url})")
    markdown_body = "\n".join(lines).strip()
    short_summary = (
        f"刷新 {ok_cards}/{len(sections)} 张卡片，活跃异动 {len(active_anoms)} 条，"
        f"新增异动 {len(new_anoms)} 条（{elapsed_ms / 1000:.2f}s）"
    )
    return markdown_body, short_summary


def build_webhook_request(
    channel_type: str,
    url: str,
    title: str,
    markdown_body: str,
    *,
    secret: str | None = None,
    share_url: str | None = None,
) -> tuple[str, dict[str, Any], dict[str, str]]:
    """Build target URL, JSON payload, and headers for Feishu, DingTalk, WeCom, or generic webhook."""
    channel = (channel_type or "webhook").strip().lower()
    sec = (secret or "").strip()
    headers: dict[str, str] = {"Content-Type": "application/json"}
    now_sec = str(int(time.time()))

    if channel == "feishu":
        elements: list[dict[str, Any]] = [
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": markdown_body},
            }
        ]
        if share_url:
            elements.append(
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "查看交互式完整看板"},
                            "type": "primary",
                            "url": share_url,
                        }
                    ],
                }
            )
        payload: dict[str, Any] = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "template": "indigo",
                    "title": {"tag": "plain_text", "content": f"📊 {title}"},
                },
                "elements": elements,
            },
        }
        if sec:
            string_to_sign = f"{now_sec}\n{sec}".encode("utf-8")
            sign = base64.b64encode(
                hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
            ).decode("utf-8")
            payload["timestamp"] = now_sec
            payload["sign"] = sign
        return url, payload, headers

    if channel == "dingtalk":
        target_url = url
        if sec:
            ts_ms = str(int(time.time() * 1000))
            string_to_sign = f"{ts_ms}\n{sec}".encode("utf-8")
            sign = quote_plus(
                base64.b64encode(
                    hmac.new(sec.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
                ).decode("utf-8")
            )
            parsed = urlparse(url)
            q = dict(parse_qsl(parsed.query, keep_blank_values=True))
            q["timestamp"] = ts_ms
            q["sign"] = sign
            target_url = urlunparse(parsed._replace(query=urlencode(q)))
        payload = {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": f"### 📊 {title}\n\n{markdown_body}",
            },
        }
        return target_url, payload, headers

    if channel == "wecom":
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": f"### 📊 {title}\n{markdown_body}"},
        }
        return url, payload, headers

    payload = {
        "event": "metricpilot.report_digest",
        "title": title,
        "markdown": markdown_body,
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }
    if share_url:
        payload["share_url"] = share_url
    if sec:
        raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers["X-MetricPilot-Signature"] = hmac.new(
            sec.encode("utf-8"), raw_bytes, digestmod=hashlib.sha256
        ).hexdigest()
    return url, payload, headers


def _check_provider_response(channel_type: str, resp: httpx.Response) -> None:
    if resp.status_code >= 400:
        raise RuntimeError(f"Webhook 返回 HTTP {resp.status_code}: {resp.text[:240]}")
    if channel_type in {"feishu", "dingtalk", "wecom"}:
        try:
            body = resp.json()
        except Exception:
            return
        if isinstance(body, dict):
            code = body.get("code")
            if code is not None and code != 0:
                raise RuntimeError(f"推送失败（code={code}）: {body.get('msg') or body}")
            errcode = body.get("errcode")
            if errcode is not None and errcode != 0:
                raise RuntimeError(f"推送失败（errcode={errcode}）: {body.get('errmsg') or body}")


async def _post_webhook(
    channel_type: str,
    target_url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = 3,
    retry_base_seconds: float = 1.0,
) -> int:
    """Deliver webhook payload with exponential backoff on transient 429/5xx/network errors."""
    total_attempts = max(1, int(max_retries))
    base_delay = max(0.0, float(retry_base_seconds))

    async def _send_once(client: httpx.AsyncClient) -> tuple[bool, int | None, str]:
        resp = await client.post(target_url, json=payload, headers=headers)
        if resp.status_code == 429 or resp.status_code >= 500:
            return False, resp.status_code, f"Webhook 返回 HTTP {resp.status_code}: {resp.text[:240]}"
        _check_provider_response(channel_type, resp)
        return True, resp.status_code, ""

    for attempt in range(1, total_attempts + 1):
        try:
            if http_client is not None:
                ok, status_code, err_msg = await _send_once(http_client)
            else:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    ok, status_code, err_msg = await _send_once(client)
            if ok:
                return attempt
            if attempt >= total_attempts:
                raise RuntimeError(err_msg)
            logger.warning(
                "webhook_delivery_retrying",
                channel_type=channel_type,
                attempt=attempt,
                status_code=status_code,
            )
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            if attempt >= total_attempts:
                raise RuntimeError(f"Webhook 网络请求失败（已重试 {total_attempts} 次）: {exc}") from exc
            logger.warning(
                "webhook_delivery_retrying",
                channel_type=channel_type,
                attempt=attempt,
                error=str(exc),
            )
        if base_delay > 0:
            await asyncio.sleep(base_delay * (2 ** (attempt - 1)))
    return total_attempts


async def execute_subscription_delivery(
    db_manager: DatabaseManager,
    settings: Settings,
    subscription_id: str,
    *,
    trigger: str = "scheduled",
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Refresh a saved report with zero LLM calls and deliver its digest via webhook."""
    started = time.perf_counter()
    now = datetime.now(timezone.utc)
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)

    owner_id: str | None = None
    owner_access_error: str | None = None
    rls_rules: list[RlsRule] = []
    mask_rules: list[MaskRule] = []

    async with db_manager.session() as session:
        sub = await session.get(ReportSubscriptionModel, subscription_id)
        if sub is None:
            raise LookupError("订阅规则不存在")
        report_row = await session.get(SavedReportModel, sub.saved_report_id)
        if report_row is None:
            raise LookupError("关联的常用报表不存在")
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(report_row.knowledge_base_id)
        if scope is None:
            raise LookupError("关联的知识库不存在")

        owner_id = sub.owner_id or report_row.owner_id
        if owner_id:
            try:
                owner_user = await session.get(UserModel, owner_id)
            except Exception:
                owner_user = None
            if owner_user is not None:
                if not bool(owner_user.is_active):
                    owner_access_error = "订阅创建人账号已禁用，已拒绝推送"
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
                        owner_access_error = "订阅创建人已失去该知识库访问权限，已拒绝推送"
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
                            logger.debug("subscription_policy_load_skipped", error=str(pol_exc))

        sub_meta = {
            "id": sub.id,
            "name": sub.name,
            "saved_report_id": sub.saved_report_id,
            "channel_type": sub.channel_type,
            "webhook_url_encrypted": sub.webhook_url_encrypted,
            "secret_encrypted": sub.secret_encrypted,
            "schedule_kind": sub.schedule_kind,
            "schedule_time": sub.schedule_time,
            "schedule_weekday": sub.schedule_weekday,
            "interval_minutes": sub.interval_minutes,
            "only_on_anomaly": bool(sub.only_on_anomaly),
        }
        report_title = report_row.title
        prev_report = dict(report_row.report_json or {})

    status = "ok"
    error_message: str | None = None
    summary_text = ""
    share_url: str | None = None

    try:
        if owner_access_error:
            raise PermissionError(owner_access_error)
        sections = list(prev_report.get("sections") or [])
        if rls_rules or mask_rules:
            refreshed_sections = await refresh_saved_report_sections(
                db_manager,
                settings,
                scope,
                sections,
                rls_rules=rls_rules,
                mask_rules=mask_rules,
            )
        else:
            refreshed_sections = await refresh_saved_report_sections(
                db_manager,
                settings,
                scope,
                sections,
            )
        refreshed_anomalies = scan_deterministic_anomalies(refreshed_sections)
        refresh_diff = compute_diagnosis_diff(prev_report, refreshed_sections, refreshed_anomalies)
        refresh_ms = max(1, int((time.perf_counter() - started) * 1000))

        updated_report = dict(prev_report)
        updated_report["sections"] = refreshed_sections
        updated_report["generated_at"] = format_current_time_context()
        updated_report["last_refreshed_at"] = now.isoformat()
        updated_report["refresh_elapsed_ms"] = refresh_ms
        updated_report["refresh_diff"] = refresh_diff
        if updated_report.get("report_kind") == "autonomous_diagnosis" and refreshed_anomalies:
            updated_report["anomalies"] = refreshed_anomalies

        async with db_manager.session() as session:
            async with session.begin():
                r_row = await session.get(SavedReportModel, sub_meta["saved_report_id"])
                if r_row is not None:
                    r_row.report_json = updated_report
                    r_row.last_refreshed_at = now

        has_anomaly = bool(refreshed_anomalies or refresh_diff.get("new_anomalies"))
        if sub_meta["only_on_anomaly"] and not has_anomaly:
            status = "skipped"
            summary_text = f"已完成零模型刷新（{refresh_ms / 1000:.2f}s），未检测到异动，按策略跳过推送"
        else:
            target_raw = secret_box.decrypt(sub_meta["webhook_url_encrypted"])
            if sub_meta["channel_type"] == "email":
                recipients = validate_email_recipients(target_raw)
                share_url = await _create_delivery_share_link(
                    db_manager,
                    settings,
                    saved_report_id=sub_meta["saved_report_id"],
                    owner_id=owner_id,
                    title=report_title,
                    report_snapshot=updated_report,
                    now=now,
                )
                markdown_body, summary_text = format_report_digest(
                    title=f"{report_title}（{sub_meta['name']}）",
                    kb_name=str(updated_report.get("kb_name") or scope.name),
                    sections=refreshed_sections,
                    anomalies=refreshed_anomalies,
                    refresh_diff=refresh_diff,
                    elapsed_ms=refresh_ms,
                    share_url=share_url,
                )
                html_body = build_email_html(
                    f"{report_title}（{sub_meta['name']}）",
                    markdown_body,
                    share_url=share_url,
                )
                await _send_smtp_email(
                    settings,
                    recipients,
                    f"[MetricPilot] {report_title}（{sub_meta['name']}）",
                    markdown_body,
                    html_body,
                )
            else:
                webhook_url = target_raw
                validate_webhook_url(webhook_url)
                plain_secret = (
                    secret_box.decrypt(sub_meta["secret_encrypted"])
                    if sub_meta["secret_encrypted"]
                    else None
                )
                share_url = await _create_delivery_share_link(
                    db_manager,
                    settings,
                    saved_report_id=sub_meta["saved_report_id"],
                    owner_id=owner_id,
                    title=report_title,
                    report_snapshot=updated_report,
                    now=now,
                )
                markdown_body, summary_text = format_report_digest(
                    title=f"{report_title}（{sub_meta['name']}）",
                    kb_name=str(updated_report.get("kb_name") or scope.name),
                    sections=refreshed_sections,
                    anomalies=refreshed_anomalies,
                    refresh_diff=refresh_diff,
                    elapsed_ms=refresh_ms,
                    share_url=share_url,
                )
                target_url, payload, headers = build_webhook_request(
                    sub_meta["channel_type"],
                    webhook_url,
                    report_title,
                    markdown_body,
                    secret=plain_secret,
                    share_url=share_url,
                )
                attempts = await _post_webhook(
                    sub_meta["channel_type"],
                    target_url,
                    payload,
                    headers,
                    http_client=http_client,
                    max_retries=getattr(settings, "webhook_max_retries", 3),
                    retry_base_seconds=getattr(settings, "webhook_retry_base_seconds", 1.0),
                )
                if attempts > 1:
                    summary_text = f"{summary_text}（重试 {attempts - 1} 次后成功）"
    except Exception as exc:
        status = "error"
        error_message = str(exc)[:500]
        summary_text = f"推送失败：{error_message}"
        logger.warning(
            "report_subscription_delivery_failed",
            subscription_id=subscription_id,
            error=error_message,
        )

    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    next_run = compute_next_run_at(
        sub_meta["schedule_kind"],
        sub_meta["schedule_time"],
        sub_meta["schedule_weekday"],
        sub_meta["interval_minutes"],
        now=now,
        tz_name=settings.subscription_timezone,
    )
    log_id = f"dlv_{uuid.uuid4().hex[:16]}"
    async with db_manager.session() as session:
        async with session.begin():
            sub = await session.get(ReportSubscriptionModel, subscription_id)
            if sub is not None:
                sub.last_run_at = now
                sub.next_run_at = next_run
                sub.last_status = status
                sub.last_error = error_message
            session.add(
                ReportDeliveryLogModel(
                    id=log_id,
                    subscription_id=subscription_id,
                    saved_report_id=sub_meta["saved_report_id"],
                    trigger=trigger,
                    status=status,
                    summary_text=summary_text,
                    error_message=error_message,
                    elapsed_ms=elapsed_ms,
                )
            )

    return {
        "id": log_id,
        "subscription_id": subscription_id,
        "trigger": trigger,
        "status": status,
        "summary_text": summary_text,
        "error_message": error_message,
        "elapsed_ms": elapsed_ms,
        "last_run_at": now.isoformat(),
        "next_run_at": next_run.isoformat(),
        "share_url": share_url,
    }


class ReportSubscriptionScheduler:
    """Lightweight asyncio poller executing due report subscriptions."""

    def __init__(self, db_manager: DatabaseManager, settings: Settings) -> None:
        self._db_manager = db_manager
        self._settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        poll_sec = int(getattr(self._settings, "subscription_poll_seconds", 30) or 0)
        if poll_sec <= 0 or self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(max(10, poll_sec)))

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_due_once(self) -> None:
        now = datetime.now(timezone.utc)
        claimed_ids: list[str] = []
        async with self._db_manager.session() as session:
            async with session.begin():
                rows = (
                    await session.execute(
                        select(ReportSubscriptionModel)
                        .where(
                            ReportSubscriptionModel.is_enabled.is_(True),
                            ReportSubscriptionModel.next_run_at.is_not(None),
                            ReportSubscriptionModel.next_run_at <= now,
                        )
                        .with_for_update(skip_locked=True)
                        .limit(20)
                    )
                ).scalars().all()
                for sub in rows:
                    # Optimistically advance next_run_at before releasing row lock
                    # so sibling worker replicas will not double-send this tick.
                    sub.next_run_at = compute_next_run_at(
                        sub.schedule_kind,
                        sub.schedule_time,
                        sub.schedule_weekday,
                        sub.interval_minutes,
                        now=now,
                        tz_name=self._settings.subscription_timezone,
                    )
                    claimed_ids.append(sub.id)
        if not claimed_ids:
            return
        sem = asyncio.Semaphore(3)

        async def _dispatch(sub_id: str) -> None:
            async with sem:
                try:
                    await execute_subscription_delivery(
                        self._db_manager, self._settings, sub_id, trigger="scheduled"
                    )
                except Exception as exc:
                    logger.warning("subscription_dispatch_error", sub_id=sub_id, error=str(exc))

        await asyncio.gather(*(_dispatch(sid) for sid in claimed_ids))

    async def _loop(self, poll_sec: int) -> None:
        while not self._stop_event.is_set():
            try:
                await self._run_due_once()
            except Exception as exc:
                logger.warning("subscription_scheduler_tick_error", error=str(exc))
            try:
                from metric_pilot.reports.alerts import run_due_metric_alerts_once

                await run_due_metric_alerts_once(self._db_manager, self._settings)
            except Exception as exc:
                logger.warning("metric_alert_scheduler_tick_error", error=str(exc))
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=poll_sec)
            except asyncio.TimeoutError:
                continue
