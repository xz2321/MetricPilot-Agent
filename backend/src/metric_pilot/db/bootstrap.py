"""Idempotent bootstrap for the default admin account and legacy ownership backfill."""

from sqlalchemy import select, text

from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import UserModel
from metric_pilot.security.auth import hash_password

logger = get_logger(__name__)

DEFAULT_ADMIN_ID = "user_admin"


async def ensure_default_admin_and_backfill(
    db_manager: DatabaseManager,
    settings: Settings,
) -> str:
    """Ensure at least one admin exists and assign legacy unowned rows to that admin."""
    async with db_manager.session() as session:
        async with session.begin():
            existing_admin = (
                await session.execute(
                    select(UserModel)
                    .where(UserModel.role == "admin")
                    .order_by(UserModel.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()

            if existing_admin is None:
                admin_username = (settings.default_admin_username or "admin").strip() or "admin"
                admin_password = settings.default_admin_password or "admin123456"
                existing_by_name = (
                    await session.execute(
                        select(UserModel).where(UserModel.username == admin_username)
                    )
                ).scalar_one_or_none()
                if existing_by_name is not None:
                    existing_by_name.role = "admin"
                    existing_by_name.is_active = True
                    admin_id = existing_by_name.id
                else:
                    admin_user = UserModel(
                        id=DEFAULT_ADMIN_ID,
                        username=admin_username,
                        display_name="系统管理员",
                        password_hash=hash_password(admin_password),
                        role="admin",
                        is_active=True,
                    )
                    session.add(admin_user)
                    await session.flush()
                    admin_id = admin_user.id
                    logger.info("default_admin_initialized", username=admin_username)
            else:
                admin_id = existing_admin.id

            # Preserve demo/legacy knowledge bases as public owned by admin
            await session.execute(
                text(
                    "UPDATE app.knowledge_bases "
                    "SET owner_id = :admin_id, visibility = 'public' "
                    "WHERE owner_id IS NULL"
                ),
                {"admin_id": admin_id},
            )
            for tbl in (
                "app.datasources",
                "app.sessions",
                "app.saved_reports",
                "app.ingestion_drafts",
                "app.ingestion_jobs",
            ):
                await session.execute(
                    text(f"UPDATE {tbl} SET owner_id = :admin_id WHERE owner_id IS NULL"),
                    {"admin_id": admin_id},
                )
    return admin_id
