"""Built-in current time and relative date range resolution tools."""

import calendar
import json
import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BUILTIN_TOOL_NAMES = ("get_current_time", "resolve_relative_date_range")

_WEEKDAYS_ZH = (
    "星期一",
    "星期二",
    "星期三",
    "星期四",
    "星期五",
    "星期六",
    "星期日",
)
_LAST_N_DAYS_ZH_RE = re.compile(r"^(?:最近|近|过去)\s*(\d+)\s*天$")
_LAST_N_DAYS_EN_RE = re.compile(r"^last[_\s]+(\d+)[_\s]+days?$", re.IGNORECASE)


def _resolve_timezone(tz_name: str | None) -> tuple[tzinfo, str]:
    """Resolve an IANA timezone or safe fixed-offset fallback on Windows without tzdata."""
    raw = (tz_name or "Asia/Shanghai").strip() or "Asia/Shanghai"
    try:
        return ZoneInfo(raw), raw
    except (ZoneInfoNotFoundError, ValueError):
        normalized = raw.lower()
        if normalized in {"asia/shanghai", "asia/beijing", "prc", "cst", "utc+8", "utc+08:00"}:
            return timezone(timedelta(hours=8)), "Asia/Shanghai"
        if normalized in {"utc", "gmt", "etc/utc"}:
            return timezone.utc, "UTC"
        local_tz = datetime.now().astimezone().tzinfo or timezone(timedelta(hours=8))
        return local_tz, raw


def get_current_time(timezone_name: str = "Asia/Shanghai") -> dict[str, Any]:
    """Return current date, time, weekday, ISO timestamp, and timezone."""
    tz, label = _resolve_timezone(timezone_name)
    now = datetime.now(tz)
    return {
        "iso": now.isoformat(timespec="seconds"),
        "date": now.date().isoformat(),
        "time": now.strftime("%H:%M:%S"),
        "weekday": _WEEKDAYS_ZH[now.weekday()],
        "timezone": label,
        "timestamp": int(now.timestamp()),
    }


def format_current_time_context(now_info: dict[str, Any] | None = None) -> str:
    """Format a compact one-line current time header for LLM prompts."""
    info = now_info or get_current_time()
    return f"{info['date']} {info['time']} ({info['weekday']}, {info['timezone']})"


def resolve_relative_date_range(
    expression: str,
    *,
    reference_date: date | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> dict[str, Any]:
    """Convert a Chinese/English relative date phrase into concrete [start_date, end_date]."""
    raw_expr = (expression or "").strip()
    if not raw_expr:
        raise ValueError("日期表达式不能为空")

    if reference_date is None:
        tz, tz_label = _resolve_timezone(timezone_name)
        ref = datetime.now(tz).date()
    else:
        tz_label = timezone_name
        ref = reference_date

    norm = raw_expr.lower().replace(" ", "_")

    if norm in {"今天", "today"}:
        start = end = ref
    elif norm in {"昨天", "yesterday"}:
        start = end = ref - timedelta(days=1)
    elif norm in {"前天"}:
        start = end = ref - timedelta(days=2)
    elif norm in {"本周", "这周", "this_week"}:
        start = ref - timedelta(days=ref.weekday())
        end = ref
    elif norm in {"上周", "last_week"}:
        this_monday = ref - timedelta(days=ref.weekday())
        start = this_monday - timedelta(days=7)
        end = this_monday - timedelta(days=1)
    elif norm in {"本月", "这个月", "this_month"}:
        start = ref.replace(day=1)
        end = ref
    elif norm in {"上个月", "上月", "last_month"}:
        first_this_month = ref.replace(day=1)
        end = first_this_month - timedelta(days=1)
        start = end.replace(day=1)
    elif norm in {"今年", "本年", "this_year"}:
        start = date(ref.year, 1, 1)
        end = ref
    elif norm in {"去年", "last_year"}:
        start = date(ref.year - 1, 1, 1)
        end = date(ref.year - 1, 12, 31)
    else:
        m_zh = _LAST_N_DAYS_ZH_RE.match(raw_expr)
        m_en = _LAST_N_DAYS_EN_RE.match(raw_expr)
        match = m_zh or m_en
        if match is None:
            raise ValueError(
                f"暂不支持的相对日期表达式: {expression!r}。"
                "支持 今天、昨天、本周、上周、本月、上个月、今年、去年、近N天 等。"
            )
        days = int(match.group(1))
        if days <= 0 or days > 3650:
            raise ValueError("天数 N 必须在 1 到 3650 之间")
        start = ref - timedelta(days=days - 1)
        end = ref

    # Compute full month end for informational reference when useful
    _ = calendar.monthrange(ref.year, ref.month)
    return {
        "expression": raw_expr,
        "reference_date": ref.isoformat(),
        "timezone": tz_label,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": (end - start).days + 1,
    }


def execute_builtin_tool(name: str, args: dict[str, Any] | None = None) -> tuple[str, bool]:
    """Execute one of MetricPilot's built-in local tools and return (json_output, is_error)."""
    payload = args if isinstance(args, dict) else {}
    try:
        if name == "get_current_time":
            tz_name = str(payload.get("timezone_name") or "Asia/Shanghai")
            result = get_current_time(tz_name)
            return json.dumps(result, ensure_ascii=False), False

        if name == "resolve_relative_date_range":
            expr = str(payload.get("expression") or "").strip()
            ref_raw = payload.get("reference_date")
            ref_date = date.fromisoformat(str(ref_raw).strip()) if ref_raw else None
            tz_name = str(payload.get("timezone_name") or "Asia/Shanghai")
            result = resolve_relative_date_range(
                expr, reference_date=ref_date, timezone_name=tz_name
            )
            return json.dumps(result, ensure_ascii=False), False

        return json.dumps({"error": f"未知内置工具: {name}"}, ensure_ascii=False), True
    except Exception as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False), True
