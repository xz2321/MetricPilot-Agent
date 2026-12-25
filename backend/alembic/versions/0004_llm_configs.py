"""Online runtime-editable LLM provider configurations.

Revision ID: 0004_llm_configs
Revises: 0003_security_audit_shares_drift
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

import metric_pilot.db.models  # noqa: F401
from metric_pilot.db.base import Base

revision: str = "0004_llm_configs"
down_revision: str | None = "0003_security_audit_shares_drift"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.llm_configs")
