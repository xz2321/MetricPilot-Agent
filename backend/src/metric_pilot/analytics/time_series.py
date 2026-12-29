"""Deterministic time-series normalization, gap filling, and trend/anomaly analysis."""

import re
from datetime import date, datetime, timedelta
from typing import Any

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_QUARTER_RE = re.compile(r"^\d{4}-Q[1-4]$", re.IGNORECASE)
_WEEK_RE = re.compile(r"^(?:(\d{4})-)?W(\d{1,2})$", re.IGNORECASE)
_TIME_NAME_RE = re.compile(
    r"(date|month|quarter|week|day|period|year|日期|月份|季度|时间|周期)", re.IGNORECASE
)
_DURATION_NAME_RE = re.compile(
    r"(days|hours|minutes|seconds|duration|lead_time|delay|turnover|stockout|payment_terms|tenure|age|cycle_time|elapsed|ttl|天数|时长|账期|提前期|耗时)",
    re.IGNORECASE,
)


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _normalize_period_str(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if len(text) >= 10 and _DAY_RE.match(text[:10]):
        return text[:10]
    return text


def period_sort_key(value: Any) -> tuple[int, float, str]:
    """Return a sort key that orders numeric, quarter, week, and ISO date labels naturally."""
    text = str(value).strip()
    num = _to_number(text)
    if num is not None:
        return (0, float(num), text)
    if _QUARTER_RE.match(text):
        year = int(text[:4])
        quarter = int(text[-1])
        return (1, float(year * 10 + quarter), text)
    week_match = _WEEK_RE.match(text)
    if week_match:
        year = int(week_match.group(1) or 0)
        week = int(week_match.group(2))
        return (1, float(year * 100 + week), text)
    return (2, 0.0, text)


def detect_time_column(columns: list[str], rows: list[dict[str, Any]]) -> str | None:
    """Detect a time-axis column by value format (YYYY-MM / YYYY-MM-DD) or column name."""
    if not columns or not rows:
        return None

    for col in columns:
        samples = [row.get(col) for row in rows[:20] if row.get(col) is not None]
        if not samples:
            continue
        normalized = [_normalize_period_str(v) for v in samples]
        if all(
            _MONTH_RE.match(s) or _DAY_RE.match(s) or _QUARTER_RE.match(s)
            for s in normalized
        ):
            return col

    for col in columns:
        if not _TIME_NAME_RE.search(col) or _DURATION_NAME_RE.search(col):
            continue
        samples = [row.get(col) for row in rows[:20] if row.get(col) is not None]
        if samples:
            parsed_nums = [_to_number(v) for v in samples]
            if all(n is not None for n in parsed_nums):
                nums = [float(n) for n in parsed_nums if n is not None]
                if not all(n.is_integer() for n in nums):
                    continue
                if re.search(r"(year|年)", col, re.IGNORECASE) and all(
                    1900 <= n <= 2100 for n in nums
                ):
                    return col
                if re.search(r"(month|月)", col, re.IGNORECASE) and all(
                    1 <= n <= 12 for n in nums
                ):
                    return col
                if re.search(r"(quarter|季)", col, re.IGNORECASE) and all(
                    1 <= n <= 4 for n in nums
                ):
                    return col
                if re.search(r"(week|周)", col, re.IGNORECASE) and all(
                    1 <= n <= 53 for n in nums
                ):
                    return col
                if re.search(r"((?:^|_)(?:day|dt)$|日期)", col, re.IGNORECASE) and all(
                    1 <= n <= 31 for n in nums
                ):
                    return col
                continue
        return col
    return None


def detect_numeric_columns(
    columns: list[str],
    rows: list[dict[str, Any]],
    *,
    exclude: set[str] | None = None,
) -> list[str]:
    """Identify numeric metric columns from result rows."""
    excluded = exclude or set()
    numeric_cols: list[str] = []
    for col in columns:
        if col in excluded:
            continue
        values = [row.get(col) for row in rows[:20] if row.get(col) is not None]
        if not values:
            continue
        if all(_to_number(v) is not None for v in values):
            numeric_cols.append(col)
    return numeric_cols


def _iter_months(start_ym: str, end_ym: str) -> list[str]:
    sy, sm = int(start_ym[:4]), int(start_ym[5:7])
    ey, em = int(end_ym[:4]), int(end_ym[5:7])
    months: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em) and len(months) <= 240:
        months.append(f"{y:04d}-{m:02d}")
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1
    return months


def fill_missing_periods(
    rows: list[dict[str, Any]],
    time_col: str,
    metric_cols: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Sort rows chronologically and zero-fill missing months or short daily spans."""
    if not rows:
        return [], []

    by_period: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get(time_col) is None:
            continue
        pkey = _normalize_period_str(row[time_col])
        cleaned = dict(row)
        cleaned[time_col] = pkey
        by_period[pkey] = cleaned

    if not by_period:
        return [], []

    sorted_keys = sorted(by_period.keys(), key=period_sort_key)
    filled_keys: list[str] = []

    if all(_MONTH_RE.match(k) for k in sorted_keys):
        expected = _iter_months(sorted_keys[0], sorted_keys[-1])
    elif all(_DAY_RE.match(k) for k in sorted_keys):
        start_d = date.fromisoformat(sorted_keys[0])
        end_d = date.fromisoformat(sorted_keys[-1])
        span = (end_d - start_d).days
        if 0 <= span <= 90:
            expected = [(start_d + timedelta(days=i)).isoformat() for i in range(span + 1)]
        else:
            expected = sorted_keys
    else:
        expected = sorted_keys

    result_rows: list[dict[str, Any]] = []
    for key in expected:
        if key in by_period:
            result_rows.append(by_period[key])
        else:
            filler: dict[str, Any] = {time_col: key}
            for col in metric_cols:
                filler[col] = 0.0
            result_rows.append(filler)
            filled_keys.append(key)

    return result_rows, filled_keys


def _classify_direction(pct_changes: list[float], overall_pct: float | None) -> str:
    if not pct_changes:
        return "flat"
    pos = sum(1 for p in pct_changes if p > 3.0)
    neg = sum(1 for p in pct_changes if p < -3.0)
    if overall_pct is not None and abs(overall_pct) < 3.0 and pos == 0 and neg == 0:
        return "flat"
    if pos >= len(pct_changes) * 0.6 and (overall_pct or 0.0) > 3.0:
        return "upward"
    if neg >= len(pct_changes) * 0.6 and (overall_pct or 0.0) < -3.0:
        return "downward"
    if overall_pct is not None and abs(overall_pct) >= 10.0 and pos > neg * 1.5:
        return "upward"
    if overall_pct is not None and abs(overall_pct) >= 10.0 and neg > pos * 1.5:
        return "downward"
    return "volatile"


def analyze_time_series(
    rows: list[dict[str, Any]],
    time_col: str,
    metric_cols: list[str],
) -> dict[str, Any]:
    """Compute exact period-over-period changes, peaks, troughs, and anomalies."""
    filled_rows, filled_periods = fill_missing_periods(rows, time_col, metric_cols)
    periods = [str(r[time_col]) for r in filled_rows]

    metrics_summary: dict[str, Any] = {}
    for col in metric_cols:
        series = [
            (str(r[time_col]), _to_number(r.get(col)) or 0.0) for r in filled_rows
        ]
        if not series:
            continue

        values = [val for _, val in series]
        total = round(sum(values), 2)
        mean = round(total / len(values), 2)
        peak_p, peak_v = max(series, key=lambda item: item[1])
        trough_p, trough_v = min(series, key=lambda item: item[1])
        first_p, first_v = series[0]
        last_p, last_v = series[-1]
        overall_change_pct = (
            round((last_v - first_v) / first_v * 100, 2) if first_v != 0 else None
        )

        period_changes: list[dict[str, Any]] = []
        anomalies: list[dict[str, Any]] = []
        pct_list: list[float] = []

        for idx in range(1, len(series)):
            prev_p, prev_v = series[idx - 1]
            curr_p, curr_v = series[idx]
            delta = round(curr_v - prev_v, 2)
            pct = round(delta / prev_v * 100, 2) if prev_v != 0 else None
            entry = {
                "period": curr_p,
                "prev_period": prev_p,
                "value": round(curr_v, 2),
                "prev_value": round(prev_v, 2),
                "delta": delta,
                "pct_change": pct,
            }
            period_changes.append(entry)
            if pct is not None:
                pct_list.append(pct)
                if pct <= -15.0 or pct >= 25.0:
                    anomalies.append(
                        {
                            "period": curr_p,
                            "kind": "drop" if pct <= -15.0 else "spike",
                            "pct_change": pct,
                            "delta": delta,
                            "value": round(curr_v, 2),
                            "prev_value": round(prev_v, 2),
                        }
                    )

        metrics_summary[col] = {
            "total": total,
            "mean": mean,
            "peak": {"period": peak_p, "value": round(peak_v, 2)},
            "trough": {"period": trough_p, "value": round(trough_v, 2)},
            "first": {"period": first_p, "value": round(first_v, 2)},
            "last": {"period": last_p, "value": round(last_v, 2)},
            "overall_change_pct": overall_change_pct,
            "direction": _classify_direction(pct_list, overall_change_pct),
            "period_changes": period_changes,
            "anomalies": anomalies,
        }

    return {
        "kind": "time_series",
        "time_column": time_col,
        "period_count": len(periods),
        "start_period": periods[0] if periods else None,
        "end_period": periods[-1] if periods else None,
        "filled_periods": filled_periods,
        "rows": filled_rows,
        "metrics": metrics_summary,
    }
