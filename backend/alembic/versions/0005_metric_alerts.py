"""Custom metric threshold alerting rules and event history tables.

Revision ID: 0005_metric_alerts
Revises: 0004_llm_configs
Create Date: 2026-12-27
"""

from collections.abc import Sequence

from alembic import op

import metric_pilot.db.models  # noqa: F401
from metric_pilot.db.base import Base

revision: str = "0005_metric_alerts"
down_revision: str | None = "0004_llm_configs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.metric_alert_events")
    op.execute("DROP TABLE IF EXISTS app.metric_alert_rules")
