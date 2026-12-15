"""Deterministic anomaly detection, attribution, numeric fidelity verification, and refresh diff."""

import math
import re
import statistics
from typing import Any

from metric_pilot.analytics.attribution import analyze_period_attribution
from metric_pilot.analytics.time_series import (
    _to_number,
    detect_numeric_columns,
    detect_time_column,
)

_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])[-+]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)%?(?![A-Za-z0-9_])"
)
_DATE_OR_CODE_RE = re.compile(
    r"(?:20\d{2}[-/]\d{1,2}(?:[-/]\d{1,2})?|20\d{2}年|\d{1,2}月|\d{1,2}日|P[0-2]|Top\s*\d+|hyp_\d+)",
    re.IGNORECASE,
)


_METRIC_LABELS: dict[str, str] = {
    "gmv": "成交总额 (GMV)",
    "net_sales": "净销售额",
    "gross_profit": "毛利额",
    "gross_margin": "毛利率 (%)",
    "refund_rate": "退款率 (%)",
    "refund_rate_pct": "退款率 (%)",
    "refund_amount": "退款金额",
    "order_count": "订单数",
    "aov": "客单价",
}


def _metric_label(col: str) -> str:
    key = (col or "").strip().lower()
    return _METRIC_LABELS.get(key, col)


def _format_dim(row: dict[str, Any], dim_cols: list[str]) -> str:
    parts = [str(row.get(c) or "").strip() for c in dim_cols[:2]]
    parts = [p for p in parts if p]
    return "×".join(parts) if parts else "未知"


def _quartiles(sorted_vals: list[float]) -> tuple[float, float]:
    n = len(sorted_vals)
    mid = n // 2
    lower = sorted_vals[:mid]
    upper = sorted_vals[mid + (n % 2) :]
    q1 = statistics.median(lower) if lower else sorted_vals[0]
    q3 = statistics.median(upper) if upper else sorted_vals[-1]
    return q1, q3


def scan_deterministic_anomalies(sections: list[dict[str, Any]]) -> list[str]:
    """Deterministically detect MoM拐点, IQR/Z-Score outliers, Pareto concentration, and attribution."""
    signals: list[str] = []

    for sec in sections:
        if sec.get("status") != "done":
            continue
        title = str(sec.get("title") or sec.get("id") or "指标卡片")
        summary = sec.get("analytics_summary") or {}

        # 1. Time-series MoM anomalies
        ts = summary.get("time_series") if isinstance(summary, dict) else None
        if isinstance(ts, dict):
            metrics = ts.get("metrics") or {}
            if isinstance(metrics, dict):
                for m_name, m_stats in metrics.items():
                    if not isinstance(m_stats, dict):
                        continue
                    m_label = _metric_label(m_name)
                    for anom in (m_stats.get("anomalies") or [])[:3]:
                        if not isinstance(anom, dict):
                            continue
                        period = anom.get("period", "")
                        pct = anom.get("pct_change")
                        kind_cn = "大幅下跌" if anom.get("kind") == "drop" else "大幅冲高"
                        if pct is not None:
                            signals.append(
                                f"【{title}】{period} {m_label} 环比{kind_cn} {pct:+.1f}%（当期 {anom.get('current')} vs 上期 {anom.get('previous')}）"
                            )

        # 2. Breakdown head concentration
        breakdown = summary.get("breakdown") if isinstance(summary, dict) else None
        if isinstance(breakdown, dict):
            top_item = breakdown.get("top_item") or {}
            if isinstance(top_item, dict):
                share = _to_number(top_item.get("share_pct"))
                if share is not None and share >= 35.0:
                    signals.append(
                        f"【{title}】头部维度 {top_item.get('dimension')} 占比达 {share:.1f}%，集中度较高"
                    )

        rows = list(sec.get("rows") or [])
        cols = list(sec.get("columns") or (list(rows[0].keys()) if rows else []))
        if len(rows) < 3 or len(cols) < 2:
            continue

        time_col = detect_time_column(cols, rows)
        numeric_cols = detect_numeric_columns(
            cols, rows, exclude={time_col} if time_col else set()
        )
        dim_cols = [c for c in cols if c != time_col and c not in numeric_cols]

        # 3. Cross-period attribution on multi-period breakdown cards
        if time_col and dim_cols and numeric_cols:
            periods = sorted(
                {str(r.get(time_col) or "").strip() for r in rows if str(r.get(time_col) or "").strip()}
            )
            if len(periods) >= 2 and len(rows) > len(periods):
                primary_m = next(
                    (c for c in numeric_cols if any(k in c.lower() for k in ("gmv", "net_sales", "gross_profit", "sales"))),
                    numeric_cols[0],
                )
                primary_label = _metric_label(primary_m)
                by_period: dict[str, list[dict[str, Any]]] = {}
                period_totals: dict[str, float] = {}
                for r in rows:
                    p_val = str(r.get(time_col) or "").strip()
                    if not p_val:
                        continue
                    by_period.setdefault(p_val, []).append(r)
                    period_totals[p_val] = period_totals.get(p_val, 0.0) + (_to_number(r.get(primary_m)) or 0.0)

                steepest: tuple[float, str, str] | None = None
                for prev_p, curr_p in zip(periods[:-1], periods[1:], strict=False):
                    prev_tot = period_totals.get(prev_p, 0.0)
                    curr_tot = period_totals.get(curr_p, 0.0)
                    if prev_tot > 0:
                        pct = (curr_tot - prev_tot) / prev_tot * 100.0
                        if pct <= -15.0 and (steepest is None or pct < steepest[0]):
                            steepest = (pct, prev_p, curr_p)

                if steepest is not None:
                    _, prev_p, curr_p = steepest
                    attr = analyze_period_attribution(
                        by_period[prev_p],
                        by_period[curr_p],
                        dim_cols[0],
                        primary_m,
                    )
                    contribs = attr.get("contributions") or []
                    if contribs and attr.get("total_delta", 0.0) < 0:
                        top_c = next((c for c in contribs if c.get("delta", 0.0) < 0), contribs[0])
                        signals.append(
                            f"【{title}】归因拆解：{curr_p} 相比 {prev_p} 的 {primary_label} 变动 {attr['total_delta']:+,.2f}，{top_c['dimension']} 贡献了 {abs(float(top_c['contribution_pct'])):.1f}%"
                        )

        # 4. Full-row statistical outlier scan (IQR/Z-Score + ratio threshold) & Pareto 80/20
        for col in numeric_cols:
            pairs: list[tuple[str, float]] = []
            for r in rows:
                num = _to_number(r.get(col))
                if num is not None:
                    label = _format_dim(r, dim_cols) if dim_cols else str(r.get(time_col) or "未知")
                    pairs.append((label, num))
            if len(pairs) < 3:
                continue

            vals = [v for _, v in pairs]
            med = statistics.median(vals)
            col_l = col.lower()
            col_label = _metric_label(col)
            flagged_col_dims: set[tuple[str, str]] = set()

            # IQR & Z-Score outlier check across full row set (preferred richer signal)
            if len(pairs) >= 4:
                mean = statistics.mean(vals)
                stdev = statistics.pstdev(vals)
                q1, q3 = _quartiles(sorted(vals))
                iqr = q3 - q1

                if any(k in col_l for k in ("refund", "退款")):
                    hi_dim, hi_val = max(pairs, key=lambda item: item[1])
                    z = (hi_val - mean) / stdev if stdev > 1e-9 else 0.0
                    is_iqr_hi = iqr > 0 and hi_val > q3 + 1.5 * iqr
                    if (z >= 1.8 or is_iqr_hi) and hi_val > 0:
                        signals.append(
                            f"【{title}】离群高值（Z={z:.1f}）：{hi_dim} 的 {col_label} 达 {hi_val:,.2f}（均值 {mean:,.2f}）"
                        )
                        flagged_col_dims.add((hi_dim, col))
                elif any(k in col_l for k in ("margin", "毛利率", "gmv", "gross_profit")):
                    lo_dim, lo_val = min(pairs, key=lambda item: item[1])
                    z = (lo_val - mean) / stdev if stdev > 1e-9 else 0.0
                    is_iqr_lo = iqr > 0 and lo_val < q1 - 1.5 * iqr
                    if (z <= -1.8 or is_iqr_lo) and mean > 0:
                        signals.append(
                            f"【{title}】离群低谷（Z={z:.1f}）：{lo_dim} 的 {col_label} 跌至 {lo_val:,.2f}（均值 {mean:,.2f}）"
                        )
                        flagged_col_dims.add((lo_dim, col))

            if any(k in col_l for k in ("refund", "退款")):
                top_dim, top_val = max(pairs, key=lambda item: item[1])
                if (top_dim, col) not in flagged_col_dims and med > 0 and top_val >= max(med * 1.5, 3.0):
                    signals.append(
                        f"【{title}】{top_dim} 的 {col_label} 达到 {top_val:,.2f}（显著高于中位数 {med:,.2f}）"
                    )
            elif any(k in col_l for k in ("margin", "毛利率")):
                low_dim, low_val = min(pairs, key=lambda item: item[1])
                if (low_dim, col) not in flagged_col_dims and med > 0 and low_val <= med * 0.85:
                    signals.append(
                        f"【{title}】{low_dim} 的 {col_label} 仅 {low_val:,.2f}（低于中位数 {med:,.2f}）"
                    )

            # Pareto concentration check for additive volume/amount metrics
            if (
                len(pairs) >= 4
                and not time_col
                and any(k in col_l for k in ("refund_amount", "退款金额", "gmv", "gross_profit"))
                and all(v >= 0 for v in vals)
            ):
                total_sum = sum(vals)
                if total_sum > 0:
                    sorted_pairs = sorted(pairs, key=lambda item: item[1], reverse=True)
                    top2_sum = sorted_pairs[0][1] + sorted_pairs[1][1]
                    top2_share = top2_sum / total_sum * 100.0
                    if top2_share >= 60.0:
                        signals.append(
                            f"【{title}】帕累托集中：前 2 项（{sorted_pairs[0][0]}、{sorted_pairs[1][0]}）合计占 {col_label} 总量的 {top2_share:.1f}%"
                        )

    deduped: list[str] = []
    seen: set[str] = set()
    for s in signals:
        if s not in seen:
            seen.add(s)
            deduped.append(s)
    return deduped[:8]


def _collect_nested_numbers(obj: Any, sink: set[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        val = float(obj)
        if math.isfinite(val):
            sink.add(val)
            sink.add(abs(val))
            if 0 < abs(val) < 1:
                sink.add(round(abs(val) * 100.0, 4))
        return
    if isinstance(obj, str):
        parsed = _to_number(obj.replace("%", ""))
        if parsed is not None and math.isfinite(parsed):
            sink.add(parsed)
            sink.add(abs(parsed))
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_nested_numbers(v, sink)
        return
    if isinstance(obj, list):
        for item in obj:
            _collect_nested_numbers(item, sink)


_RATE_LIKE_RE = re.compile(r"(rate|ratio|margin|pct|percent|率|占比|比例)", re.IGNORECASE)


def _collect_grounded_numbers(sections: list[dict[str, Any]]) -> set[float]:
    grounded: set[float] = set()

    for sec in sections:
        if sec.get("status") != "done":
            continue
        _collect_nested_numbers(sec.get("kpis"), grounded)
        _collect_nested_numbers(sec.get("analytics_summary"), grounded)

        rows = list(sec.get("rows") or [])
        cols = list(sec.get("columns") or (list(rows[0].keys()) if rows else []))
        _collect_nested_numbers(rows, grounded)

        if not rows or not cols:
            continue

        time_col = detect_time_column(cols, rows)
        numeric_cols = detect_numeric_columns(
            cols, rows, exclude={time_col} if time_col else set()
        )
        dim_cols = [c for c in cols if c != time_col and c not in numeric_cols]
        is_pure_time_series = bool(time_col) and (not dim_cols)

        for col in numeric_cols:
            vals = [_to_number(r.get(col)) for r in rows]
            clean_vals = [v for v in vals if v is not None]
            if not clean_vals:
                continue
            is_additive = not _RATE_LIKE_RE.search(col)
            if is_additive:
                col_sum = sum(clean_vals)
                grounded.add(col_sum)
                grounded.add(abs(col_sum))
                if len(clean_vals) >= 2:
                    top2 = sorted(clean_vals, reverse=True)[:2]
                    top2_sum = sum(top2)
                    grounded.add(top2_sum)
                    if col_sum > 0:
                        grounded.add(top2_sum / col_sum * 100.0)
                        for v in clean_vals:
                            grounded.add(v / col_sum * 100.0)

            # Time-series deltas & pct changes only when rows represent consecutive periods
            if is_pure_time_series and len(clean_vals) >= 2:
                for prev_v, curr_v in zip(clean_vals[:-1], clean_vals[1:], strict=False):
                    delta = curr_v - prev_v
                    grounded.add(delta)
                    grounded.add(abs(delta))
                    if prev_v != 0:
                        pct = delta / prev_v * 100.0
                        grounded.add(pct)
                        grounded.add(abs(pct))

    return grounded


def _extract_candidate_numbers(text: str) -> list[tuple[str, float]]:
    cleaned = _DATE_OR_CODE_RE.sub(" ", text or "")
    results: list[tuple[str, float]] = []
    for match in _NUMBER_RE.finditer(cleaned):
        raw_tok = match.group(0)
        is_pct = raw_tok.endswith("%")
        num_str = raw_tok.rstrip("%").replace(",", "")
        try:
            val = float(num_str)
        except ValueError:
            continue
        if not math.isfinite(val):
            continue
        # Ignore calendar years and small ordinal counts without decimal or %
        if not is_pct and "." not in num_str and (2018 <= abs(val) <= 2035 or 0 <= abs(val) <= 15):
            continue
        results.append((raw_tok, val))
    return results


def verify_diagnosis_fidelity(
    diagnosis: dict[str, Any],
    sections: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify whether cited numbers in the synthesized diagnosis are grounded in real SQL sections."""
    grounded_pool = _collect_grounded_numbers(sections)

    texts: list[str] = [str(diagnosis.get("executive_summary") or "")]
    for h in diagnosis.get("hypotheses") or []:
        if isinstance(h, dict):
            texts.append(str(h.get("evidence_summary") or ""))
    for kf in diagnosis.get("key_findings") or []:
        texts.append(str(kf or ""))
    for act in diagnosis.get("action_items") or []:
        if isinstance(act, dict):
            texts.append(str(act.get("rationale") or ""))

    checked = 0
    grounded = 0
    unverified: list[str] = []

    for txt in texts:
        for raw_tok, val in _extract_candidate_numbers(txt):
            checked += 1
            tol = max(0.15, abs(val) * 0.005)
            is_match = any(
                abs(val - g) <= tol or abs(abs(val) - abs(g)) <= tol
                for g in grounded_pool
            )
            if is_match:
                grounded += 1
            elif raw_tok not in unverified:
                unverified.append(raw_tok)

    score = round(grounded / checked * 100.0, 1) if checked > 0 else 100.0
    return {
        "checked_numbers": checked,
        "grounded_numbers": grounded,
        "unverified_numbers": unverified[:5],
        "fidelity_score": score,
    }


def should_trigger_reflection(drilldown_sections: list[dict[str, Any]]) -> tuple[bool, str]:
    """Decide whether a bounded round-2 reflection drill-down is warranted."""
    if not drilldown_sections:
        return False, ""

    for sec in drilldown_sections:
        if sec.get("status") == "error" or int(sec.get("row_count") or 0) == 0:
            return True, "部分第一轮下钻未命中或执行失败，切换维度补充取数"

    for sec in drilldown_sections:
        rows = list(sec.get("rows") or [])
        cols = list(sec.get("columns") or (list(rows[0].keys()) if rows else []))
        if not rows or not cols:
            continue
        for col in cols:
            col_l = col.lower()
            vals = [_to_number(r.get(col)) for r in rows]
            clean = [v for v in vals if v is not None]
            if not clean:
                continue
            if any(k in col_l for k in ("refund_rate", "退款率")) and max(clean) >= 15.0:
                return True, f"检测到超高退款异常（{max(clean):.1f}%），继续下钻定位具体 SKU/活动/大区根因"
            if (
                len(clean) >= 3
                and any(k in col_l for k in ("refund_amount", "退款金额"))
                and all(v >= 0 for v in clean)
            ):
                tot = sum(clean)
                if tot > 0 and max(clean) / tot >= 0.45:
                    return True, "异常高度集中于单个头部组合，追加更细粒度根因拆解"

    return False, ""


def compute_diagnosis_diff(
    prev_report: dict[str, Any],
    refreshed_sections: list[dict[str, Any]],
    refreshed_anomalies: list[str],
) -> dict[str, Any]:
    """Compare KPI values and anomalies between previous saved snapshot and refreshed execution."""
    def _extract_kpis(sections: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        for sec in sections:
            if sec.get("kind") == "kpi" and isinstance(sec.get("kpis"), list):
                out: dict[str, dict[str, Any]] = {}
                for item in sec["kpis"]:
                    if not isinstance(item, dict):
                        continue
                    key = str(item.get("key") or item.get("label") or "")
                    if not key:
                        continue
                    num = _to_number(item.get("raw_value"))
                    if num is None:
                        num = _to_number(str(item.get("value") or "").replace("%", "").replace(",", ""))
                    out[key] = {
                        "key": key,
                        "label": str(item.get("label") or key),
                        "num": num,
                        "value": str(item.get("value") or ""),
                    }
                return out
        return {}

    prev_kpis = _extract_kpis(list(prev_report.get("sections") or []))
    curr_kpis = _extract_kpis(refreshed_sections)
    prev_by_label = {item["label"]: item for item in prev_kpis.values() if item.get("label")}
    kpi_deltas: list[dict[str, Any]] = []

    for key, curr in curr_kpis.items():
        prev = prev_kpis.get(key) or prev_by_label.get(curr["label"])
        if not prev:
            continue
        p_num, c_num = prev["num"], curr["num"]
        if p_num is None or c_num is None:
            continue
        delta = round(c_num - p_num, 2)
        delta_pct = round(delta / p_num * 100.0, 2) if p_num != 0 else None
        direction = "flat" if abs(delta) < 1e-6 else ("up" if delta > 0 else "down")
        kpi_deltas.append(
            {
                "key": key,
                "label": curr["label"],
                "previous": prev["value"],
                "current": curr["value"],
                "delta": delta,
                "delta_pct": delta_pct,
                "direction": direction,
            }
        )

    prev_anom_set = {str(a) for a in (prev_report.get("anomalies") or []) if str(a).strip()}
    curr_anom_set = {str(a) for a in refreshed_anomalies if str(a).strip()}
    new_anomalies = [a for a in refreshed_anomalies if a not in prev_anom_set]
    resolved_anomalies = [a for a in (prev_report.get("anomalies") or []) if a not in curr_anom_set]
    persistent_count = len(prev_anom_set & curr_anom_set)

    return {
        "compared_at": str(
            prev_report.get("last_refreshed_at") or prev_report.get("generated_at") or ""
        ),
        "kpi_deltas": kpi_deltas,
        "new_anomalies": new_anomalies[:5],
        "resolved_anomalies": resolved_anomalies[:5],
        "persistent_count": persistent_count,
    }
