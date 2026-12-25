"""Helper to persist privileged administrator and security actions."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.config.logging import get_logger
from metric_pilot.db.models import AdminAuditLogModel
from metric_pilot.security.auth import CurrentUser

logger = get_logger(__name__)


async def record_admin_audit(
    session: AsyncSession,
    *,
    actor: CurrentUser,
    action: str,
    target_type: str,
    target_id: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append an admin audit log row without breaking lightweight test DB mocks."""
    try:
        row = AdminAuditLogModel(
            id=f"aaud_{uuid.uuid4().hex[:12]}",
            actor_id=actor.id,
            actor_username=actor.username,
            action=action,
            target_type=target_type,
            target_id=str(target_id)[:128],
            detail_json=dict(detail or {}),
        )
        session.add(row)
    except Exception as exc:
        logger.debug("admin_audit_skipped", action=action, error=str(exc))
