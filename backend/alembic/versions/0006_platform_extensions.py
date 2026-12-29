"""Platform extensions: session shares, metric versions, API keys, eval runs, user preferences.

Revision ID: 0006_platform_extensions
Revises: 0005_metric_alerts
Create Date: 2026-12-29
"""

from collections.abc import Sequence

from alembic import op

import metric_pilot.db.models  # noqa: F401
from metric_pilot.db.base import Base

revision: str = "0006_platform_extensions"
down_revision: str | None = "0005_metric_alerts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.users ADD COLUMN IF NOT EXISTS preferences_json JSONB")
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.eval_runs")
    op.execute("DROP TABLE IF EXISTS app.api_keys")
    op.execute("DROP TABLE IF EXISTS app.metric_versions")
    op.execute("DROP TABLE IF EXISTS app.session_shares")
    op.execute("ALTER TABLE app.users DROP COLUMN IF EXISTS preferences_json")
