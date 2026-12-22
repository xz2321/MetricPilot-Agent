"""Enterprise RBAC, departments, RLS/masking policies, SSO, and token cost columns.

Revision ID: 0002_enterprise_rbac_rls_sso
Revises: 0001_initial_schema
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

import metric_pilot.db.models  # noqa: F401
from metric_pilot.db.base import Base

revision: str = "0002_enterprise_rbac_rls_sso"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    for stmt in (
        "ALTER TABLE app.users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE app.users ADD COLUMN IF NOT EXISTS daily_token_quota INTEGER",
        "ALTER TABLE app.users ADD COLUMN IF NOT EXISTS sso_provider VARCHAR(32)",
        "ALTER TABLE app.users ADD COLUMN IF NOT EXISTS sso_subject VARCHAR(256)",
        "CREATE INDEX IF NOT EXISTS idx_users_sso_subject ON app.users (sso_subject)",
        "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS prompt_tokens INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS completion_tokens INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS total_tokens INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS llm_calls INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE app.query_audit_logs ADD COLUMN IF NOT EXISTS estimated_cost_cny DOUBLE PRECISION NOT NULL DEFAULT 0",
    ):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.kb_access_policies")
    op.execute("DROP TABLE IF EXISTS app.kb_departments")
    op.execute("DROP TABLE IF EXISTS app.user_departments")
    op.execute("DROP TABLE IF EXISTS app.departments")
