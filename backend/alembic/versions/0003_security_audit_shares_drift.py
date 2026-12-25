"""Admin audit logs, expiring report shares, and schema drift alerts.

Revision ID: 0003_security_audit_shares_drift
Revises: 0002_enterprise_rbac_rls_sso
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

import metric_pilot.db.models  # noqa: F401
from metric_pilot.db.base import Base

revision: str = "0003_security_audit_shares_drift"
down_revision: str | None = "0002_enterprise_rbac_rls_sso"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.schema_drift_alerts")
    op.execute("DROP TABLE IF EXISTS app.report_shares")
    op.execute("DROP TABLE IF EXISTS app.admin_audit_logs")
