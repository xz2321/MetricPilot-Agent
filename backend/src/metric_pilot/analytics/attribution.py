"""Deterministic breakdown and period-over-period attribution analytics."""

from typing import Any

from metric_pilot.analytics.time_series import _to_number


def analyze_breakdown(
    rows: list[dict[str, Any]],
    dimension_col: str,
    metric_col: str,
) -> dict[str, Any]:
    """Compute share and concentration across categorical dimension values."""
    aggregated: dict[str, float] = {}
    for row in rows:
        dim_val = str(row.get(dimension_col) or "未知")
        num = _to_number(row.get(metric_col)) or 0.0
        aggregated[dim_val] = round(aggregated.get(dim_val, 0.0) + num, 2)

    total = round(sum(aggregated.values()), 2)
    sorted_items = sorted(aggregated.items(), key=lambda kv: kv[1], reverse=True)
    items = [
        {
            "dimension": dim,
            "value": val,
            "share_pct": round(val / total * 100, 2) if total != 0 else 0.0,
        }
        for dim, val in sorted_items
    ]
    top3_share = round(sum(item["share_pct"] for item in items[:3]), 2)
    return {
        "kind": "breakdown",
        "dimension_column": dimension_col,
        "metric_column": metric_col,
        "total": total,
        "item_count": len(items),
        "items": items,
        "top_item": items[0] if items else None,
        "bottom_item": items[-1] if items else None,
        "top3_share_pct": top3_share,
    }


def analyze_period_attribution(
    baseline_rows: list[dict[str, Any]],
    target_rows: list[dict[str, Any]],
    dimension_col: str,
    metric_col: str,
) -> dict[str, Any]:
    """Compute exact variance contribution by dimension between baseline and target slices."""
    base_map: dict[str, float] = {}
    for row in baseline_rows:
        key = str(row.get(dimension_col) or "未知")
        base_map[key] = round(base_map.get(key, 0.0) + (_to_number(row.get(metric_col)) or 0.0), 2)

    target_map: dict[str, float] = {}
    for row in target_rows:
        key = str(row.get(dimension_col) or "未知")
        target_map[key] = round(
            target_map.get(key, 0.0) + (_to_number(row.get(metric_col)) or 0.0), 2
        )

    baseline_total = round(sum(base_map.values()), 2)
    target_total = round(sum(target_map.values()), 2)
    total_delta = round(target_total - baseline_total, 2)
    total_pct_change = (
        round(total_delta / baseline_total * 100, 2) if baseline_total != 0 else None
    )

    all_dims = sorted(set(base_map.keys()) | set(target_map.keys()))
    contributions: list[dict[str, Any]] = []
    for dim in all_dims:
        b_val = base_map.get(dim, 0.0)
        t_val = target_map.get(dim, 0.0)
        delta = round(t_val - b_val, 2)
        pct = round(delta / b_val * 100, 2) if b_val != 0 else None
        contrib_pct = round(delta / total_delta * 100, 2) if total_delta != 0 else 0.0
        contributions.append(
            {
                "dimension": dim,
                "baseline": b_val,
                "target": t_val,
                "delta": delta,
                "pct_change": pct,
                "contribution_pct": contrib_pct,
            }
        )

    contributions.sort(key=lambda item: abs(item["delta"]), reverse=True)
    return {
        "kind": "attribution",
        "dimension_column": dimension_col,
        "metric_column": metric_col,
        "baseline_total": baseline_total,
        "target_total": target_total,
        "total_delta": total_delta,
        "total_pct_change": total_pct_change,
        "contributions": contributions,
    }
