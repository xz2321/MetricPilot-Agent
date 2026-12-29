"""Immutable metric snapshot versioning, diff summary, and rollback helpers."""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.db.models import MetricMetaModel, MetricVersionModel


def serialize_metric_row(row: MetricMetaModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "aliases": list(row.aliases or []),
        "description": row.description or "",
        "formula_sql": row.formula_sql or "",
        "dependent_columns": list(row.dependent_columns or []),
        "is_default": bool(row.is_default),
    }


def compute_metric_diff_summary(
    prev_metrics: list[dict[str, Any]],
    next_metrics: list[dict[str, Any]],
) -> str:
    """Compute a concise Chinese summary comparing two metric snapshots."""
    prev_map = {str(m.get("name") or "").strip().lower(): m for m in prev_metrics if m.get("name")}
    next_map = {str(m.get("name") or "").strip().lower(): m for m in next_metrics if m.get("name")}

    added = [str(next_map[k]["name"]) for k in next_map if k not in prev_map]
    removed = [str(prev_map[k]["name"]) for k in prev_map if k not in next_map]
    modified: list[str] = []
    for k in next_map:
        if k not in prev_map:
            continue
        p, n = prev_map[k], next_map[k]
        if (
            str(p.get("formula_sql") or "").strip() != str(n.get("formula_sql") or "").strip()
            or str(p.get("description") or "").strip() != str(n.get("description") or "").strip()
            or list(p.get("aliases") or []) != list(n.get("aliases") or [])
        ):
            modified.append(str(n["name"]))

    parts: list[str] = []
    if added:
        parts.append(f"新增 {len(added)} 项（{'、'.join(added[:5])}）")
    if modified:
        parts.append(f"修改 {len(modified)} 项（{'、'.join(modified[:5])}）")
    if removed:
        parts.append(f"移除 {len(removed)} 项（{'、'.join(removed[:5])}）")
    if not parts:
        return f"快照无公式变更（共 {len(next_metrics)} 项指标）"
    return "；".join(parts)


async def record_metric_version(
    session: AsyncSession,
    kb_id: str,
    *,
    actor_username: str = "system",
    change_note: str = "",
) -> MetricVersionModel:
    """Capture current MetricMetaModel rows for a KB as the next immutable version."""
    if hasattr(session, "flush"):
        await session.flush()
    current_rows = (
        (
            await session.execute(
                select(MetricMetaModel)
                .where(MetricMetaModel.knowledge_base_id == kb_id)
                .order_by(MetricMetaModel.name)
            )
        )
        .scalars()
        .all()
    )
    snapshot = [serialize_metric_row(r) for r in current_rows]

    latest = (
        await session.execute(
            select(MetricVersionModel)
            .where(MetricVersionModel.knowledge_base_id == kb_id)
            .order_by(MetricVersionModel.version_no.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    prev_snapshot = list(latest.metrics_snapshot_json or []) if latest is not None else []
    max_no_val = (
        await session.execute(
            select(func.coalesce(func.max(MetricVersionModel.version_no), 0)).where(
                MetricVersionModel.knowledge_base_id == kb_id
            )
        )
    ).scalar_one()
    next_no = int(max_no_val or 0) + 1
    diff_summary = compute_metric_diff_summary(prev_snapshot, snapshot)

    ver = MetricVersionModel(
        id=f"mver_{uuid.uuid4().hex[:12]}",
        knowledge_base_id=kb_id,
        version_no=next_no,
        actor_username=(actor_username or "system")[:64],
        change_note=(change_note or "")[:512],
        metrics_snapshot_json=snapshot,
        diff_summary=diff_summary,
    )
    session.add(ver)
    return ver
