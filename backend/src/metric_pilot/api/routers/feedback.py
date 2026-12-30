"""Feedback submission, admin/owner review, and Golden SQL Few-Shot flywheel endpoints."""

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, or_, select

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_embedding_provider,
)
from metric_pilot.cache.query_cache import query_cache
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    GoldenSqlExampleModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    QueryFeedbackModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb, can_manage_kb
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

logger = get_logger(__name__)
feedback_router = APIRouter(prefix="/api/feedback", tags=["feedback"])


class SubmitFeedbackRequest(BaseModel):
    """User thumbs up/down feedback payload."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    session_id: str | None = Field(default=None, max_length=64)
    message_id: str | None = Field(default=None, max_length=64)
    rating: Literal["up", "down"]
    query_text: str = Field(default="", max_length=2000)
    generated_sql: str = Field(default="", max_length=10000)
    correction_note: str = Field(default="", max_length=2000)
    expected_sql: str = Field(default="", max_length=10000)


class ReviewFeedbackRequest(BaseModel):
    """Admin or KB owner decision on a feedback item."""

    action: Literal["approve", "reject"]
    question: str | None = Field(default=None, max_length=2000)
    sql: str | None = Field(default=None, max_length=10000)
    business_rule: str = Field(default="", max_length=2000)


class CreateGoldenSqlRequest(BaseModel):
    """Directly create a curated Golden SQL example for a knowledge base."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    question: str = Field(..., min_length=2, max_length=2000)
    sql: str = Field(..., min_length=6, max_length=10000)
    business_rule: str = Field(default="", max_length=2000)
    is_active: bool = True


class UpdateGoldenSqlRequest(BaseModel):
    """Update a Golden SQL example."""

    question: str | None = Field(default=None, min_length=2, max_length=2000)
    sql: str | None = Field(default=None, min_length=6, max_length=10000)
    business_rule: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None


def _serialize_feedback(row: QueryFeedbackModel, kb_name: str = "") -> dict[str, Any]:
    return {
        "id": row.id,
        "knowledge_base_id": row.knowledge_base_id,
        "kb_name": kb_name,
        "session_id": row.session_id,
        "message_id": row.message_id,
        "user_id": row.user_id,
        "username": row.username,
        "rating": row.rating,
        "query_text": row.query_text,
        "generated_sql": row.generated_sql,
        "correction_note": row.correction_note,
        "expected_sql": row.expected_sql,
        "status": row.status,
        "golden_example_id": row.golden_example_id,
        "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


def _serialize_golden(row: GoldenSqlExampleModel, kb_name: str = "") -> dict[str, Any]:
    return {
        "id": row.id,
        "knowledge_base_id": row.knowledge_base_id,
        "kb_name": kb_name,
        "question": row.question,
        "sql": row.sql,
        "business_rule": row.business_rule,
        "source_feedback_id": row.source_feedback_id,
        "created_by": row.created_by,
        "is_active": bool(row.is_active),
        "hit_count": int(row.hit_count or 0),
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


async def _sync_golden_vector(
    session: Any,
    embedding_provider: EmbeddingProvider | None,
    example: GoldenSqlExampleModel,
) -> bool:
    """Keep MetadataVectorModel(entity_type='few_shot') synced for a Golden SQL example."""
    await session.execute(
        delete(MetadataVectorModel).where(
            MetadataVectorModel.entity_type == "few_shot",
            MetadataVectorModel.entity_id == example.id,
        )
    )
    if not example.is_active or embedding_provider is None:
        return False

    content = f"问题: {example.question}"
    if example.business_rule.strip():
        content += f"\n口径说明: {example.business_rule.strip()}"

    try:
        vectors = await embedding_provider.embed_documents([content])
        if not vectors or not vectors[0]:
            return False
        session.add(
            MetadataVectorModel(
                id=f"few_shot:{example.id}",
                knowledge_base_id=example.knowledge_base_id,
                entity_type="few_shot",
                entity_id=example.id,
                table_name="",
                content=content,
                embedding=vectors[0],
                metadata_json={"question": example.question},
            )
        )
        return True
    except Exception as exc:
        logger.warning(
            "golden_sql_vector_sync_skipped",
            example_id=example.id,
            error=str(exc),
        )
        return False


def _validate_golden_sql(raw_sql: str, scope: Any, settings: Settings) -> str:
    dialect = "mysql" if scope.dialect == "mysql" else "postgres"
    try:
        validated = validate_and_rewrite_sql(
            raw_sql,
            dialect=dialect,
            allowed_tables=set(scope.allowed_tables),
            allowed_schema=scope.schema_name,
            max_rows=settings.sql_max_rows,
        )
        return validated.sql
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"黄金 SQL 安全校验未通过：{exc}") from exc


@feedback_router.post("", status_code=201)
async def submit_feedback(
    body: SubmitFeedbackRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Record a user's thumbs up/down feedback and optional SQL correction."""
    async with db_manager.session() as session:
        async with session.begin():
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
            if scope is None:
                raise HTTPException(status_code=404, detail="知识库不存在")
            if not can_access_kb(
                scope,
                current_user.id,
                current_user.is_admin,
                user_department_ids=current_user.department_ids,
            ):
                raise HTTPException(status_code=403, detail="无权对该知识库提交反馈")

            msg_id = (body.message_id or "").strip() or None
            existing: QueryFeedbackModel | None = None
            if msg_id:
                existing = (
                    await session.execute(
                        select(QueryFeedbackModel)
                        .where(
                            QueryFeedbackModel.user_id == current_user.id,
                            QueryFeedbackModel.message_id == msg_id,
                        )
                        .order_by(desc(QueryFeedbackModel.created_at))
                    )
                ).scalars().first()

            if existing is not None:
                if existing.status != "pending":
                    raise HTTPException(
                        status_code=400, detail="该条反馈已被管理员审核，不可再修改或撤回"
                    )
                existing.rating = body.rating
                existing.query_text = body.query_text.strip()
                existing.generated_sql = body.generated_sql.strip()
                existing.correction_note = body.correction_note.strip()
                existing.expected_sql = body.expected_sql.strip()
                row = existing
            else:
                row = QueryFeedbackModel(
                    id=f"fb_{uuid.uuid4().hex[:12]}",
                    knowledge_base_id=body.knowledge_base_id,
                    session_id=body.session_id,
                    message_id=msg_id,
                    user_id=current_user.id,
                    username=current_user.username,
                    rating=body.rating,
                    query_text=body.query_text.strip(),
                    generated_sql=body.generated_sql.strip(),
                    correction_note=body.correction_note.strip(),
                    expected_sql=body.expected_sql.strip(),
                    status="pending",
                )
                session.add(row)
        await session.refresh(row)
        return _serialize_feedback(row, kb_name=scope.name)


@feedback_router.delete("/{feedback_id}")
async def cancel_feedback(
    feedback_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Allow a user to withdraw their own pending feedback (or admin to delete any)."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(QueryFeedbackModel, feedback_id)
            if row is None:
                raise HTTPException(status_code=404, detail="反馈记录不存在")
            if not current_user.is_admin:
                if row.user_id != current_user.id:
                    raise HTTPException(status_code=403, detail="无权撤回他人的反馈")
                if row.status != "pending":
                    raise HTTPException(status_code=400, detail="该反馈已被审核处理，无法撤回")
            await session.delete(row)
    return {"status": "ok"}


@feedback_router.get("")
async def list_feedback(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    status: str | None = Query(default=None, max_length=24),
    rating: str | None = Query(default=None, max_length=16),
    knowledge_base_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=80, ge=1, le=200),
) -> dict[str, Any]:
    """List query feedback entries visible to the user (all for admin; own/managed KBs otherwise)."""
    async with db_manager.session() as session:
        kb_rows = (await session.execute(select(KnowledgeBaseModel))).scalars().all()
        kb_names = {k.id: k.name for k in kb_rows}
        owned_kb_ids = [k.id for k in kb_rows if k.owner_id == current_user.id]

        base_stmt = select(QueryFeedbackModel)
        if not current_user.is_admin:
            if owned_kb_ids:
                base_stmt = base_stmt.where(
                    or_(
                        QueryFeedbackModel.user_id == current_user.id,
                        QueryFeedbackModel.knowledge_base_id.in_(owned_kb_ids),
                    )
                )
            else:
                base_stmt = base_stmt.where(QueryFeedbackModel.user_id == current_user.id)

        if knowledge_base_id and knowledge_base_id.strip():
            base_stmt = base_stmt.where(
                QueryFeedbackModel.knowledge_base_id == knowledge_base_id.strip()
            )
        if status and status.strip() in {"pending", "approved", "rejected"}:
            base_stmt = base_stmt.where(QueryFeedbackModel.status == status.strip())
        if rating and rating.strip() in {"up", "down"}:
            base_stmt = base_stmt.where(QueryFeedbackModel.rating == rating.strip())

        items = (
            await session.execute(
                base_stmt.order_by(desc(QueryFeedbackModel.created_at)).limit(limit)
            )
        ).scalars().all()

        # Stats for admin/dashboard badge
        pending_stmt = select(func.count()).select_from(QueryFeedbackModel).where(
            QueryFeedbackModel.status == "pending"
        )
        up_stmt = select(func.count()).select_from(QueryFeedbackModel).where(
            QueryFeedbackModel.rating == "up"
        )
        down_stmt = select(func.count()).select_from(QueryFeedbackModel).where(
            QueryFeedbackModel.rating == "down"
        )
        golden_stmt = select(func.count()).select_from(GoldenSqlExampleModel).where(
            GoldenSqlExampleModel.is_active.is_(True)
        )
        if not current_user.is_admin:
            pending_stmt = pending_stmt.where(
                QueryFeedbackModel.knowledge_base_id.in_(owned_kb_ids or ["__none__"])
            )
            up_stmt = up_stmt.where(QueryFeedbackModel.user_id == current_user.id)
            down_stmt = down_stmt.where(QueryFeedbackModel.user_id == current_user.id)
            golden_stmt = golden_stmt.where(
                GoldenSqlExampleModel.knowledge_base_id.in_(owned_kb_ids or ["__none__"])
            )

        return {
            "stats": {
                "pending_count": int(await session.scalar(pending_stmt) or 0),
                "up_count": int(await session.scalar(up_stmt) or 0),
                "down_count": int(await session.scalar(down_stmt) or 0),
                "golden_count": int(await session.scalar(golden_stmt) or 0),
            },
            "items": [_serialize_feedback(r, kb_name=kb_names.get(r.knowledge_base_id, "")) for r in items],
        }


@feedback_router.post("/{feedback_id}/review")
async def review_feedback(
    feedback_id: str,
    body: ReviewFeedbackRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Approve (promoting to Golden SQL + vector index) or reject a user feedback item."""
    now = datetime.now(timezone.utc)
    async with db_manager.session() as session:
        async with session.begin():
            fb = await session.get(QueryFeedbackModel, feedback_id)
            if fb is None:
                raise HTTPException(status_code=404, detail="反馈记录不存在")
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(fb.knowledge_base_id)
            if scope is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            if not can_manage_kb(scope, current_user.id, current_user.is_admin):
                raise HTTPException(status_code=403, detail="仅管理员或知识库负责人可审核反馈")

            if body.action == "reject":
                fb.status = "rejected"
                fb.reviewed_by = current_user.username
                fb.reviewed_at = now
                await record_admin_audit(
                    session,
                    actor=current_user,
                    action="feedback.review",
                    target_type="feedback",
                    target_id=fb.id,
                    detail={"action": "reject", "knowledge_base_id": fb.knowledge_base_id},
                )
                return {
                    "feedback": _serialize_feedback(fb, kb_name=scope.name),
                    "golden_example": None,
                }

            final_question = (body.question or fb.query_text).strip()
            raw_sql = (body.sql or fb.expected_sql or fb.generated_sql).strip()
            if not final_question or not raw_sql:
                raise HTTPException(status_code=400, detail="收录黄金案例必须提供问题与 SQL")

            safe_sql = _validate_golden_sql(raw_sql, scope, settings)
            golden = GoldenSqlExampleModel(
                id=f"gold_{uuid.uuid4().hex[:12]}",
                knowledge_base_id=fb.knowledge_base_id,
                question=final_question,
                sql=safe_sql,
                business_rule=(body.business_rule or fb.correction_note or "").strip(),
                source_feedback_id=fb.id,
                created_by=current_user.username,
                is_active=True,
                hit_count=0,
            )
            session.add(golden)
            await session.flush()
            await _sync_golden_vector(session, embedding_provider, golden)

            fb.status = "approved"
            fb.golden_example_id = golden.id
            fb.reviewed_by = current_user.username
            fb.reviewed_at = now
            await record_admin_audit(
                session,
                actor=current_user,
                action="feedback.review",
                target_type="feedback",
                target_id=fb.id,
                detail={
                    "action": "approve",
                    "golden_example_id": golden.id,
                    "knowledge_base_id": fb.knowledge_base_id,
                },
            )

        await session.refresh(fb)
        await session.refresh(golden)
        query_cache.invalidate_kb(fb.knowledge_base_id)
        return {
            "feedback": _serialize_feedback(fb, kb_name=scope.name),
            "golden_example": _serialize_golden(golden, kb_name=scope.name),
        }


@feedback_router.get("/golden")
async def list_golden_sql_examples(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    knowledge_base_id: str | None = Query(default=None, max_length=64),
) -> list[dict[str, Any]]:
    """List Golden SQL Few-Shot examples across accessible knowledge bases."""
    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        accessible_kbs = await repo.list_knowledge_bases(
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )
        kb_names = {str(k["id"]): str(k.get("name") or "") for k in accessible_kbs}
        accessible_ids = list(kb_names.keys())
        stmt = select(GoldenSqlExampleModel).order_by(desc(GoldenSqlExampleModel.updated_at))
        if knowledge_base_id and knowledge_base_id.strip():
            target_id = knowledge_base_id.strip()
            if not current_user.is_admin and target_id not in accessible_ids:
                raise HTTPException(status_code=403, detail="无权访问该私有知识库")
            stmt = stmt.where(GoldenSqlExampleModel.knowledge_base_id == target_id)
        elif not current_user.is_admin:
            stmt = stmt.where(
                GoldenSqlExampleModel.knowledge_base_id.in_(accessible_ids or ["__none__"])
            )
        rows = (await session.execute(stmt)).scalars().all()
        return [_serialize_golden(r, kb_name=kb_names.get(r.knowledge_base_id, "")) for r in rows]


@feedback_router.post("/golden", status_code=201)
async def create_golden_sql_example(
    body: CreateGoldenSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create a validated Golden SQL Few-Shot example directly."""
    async with db_manager.session() as session:
        async with session.begin():
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
            if scope is None:
                raise HTTPException(status_code=404, detail="知识库不存在")
            if not can_manage_kb(scope, current_user.id, current_user.is_admin):
                raise HTTPException(status_code=403, detail="仅管理员或知识库负责人可新增黄金案例")

            safe_sql = _validate_golden_sql(body.sql, scope, settings)
            golden = GoldenSqlExampleModel(
                id=f"gold_{uuid.uuid4().hex[:12]}",
                knowledge_base_id=body.knowledge_base_id,
                question=body.question.strip(),
                sql=safe_sql,
                business_rule=body.business_rule.strip(),
                created_by=current_user.username,
                is_active=body.is_active,
                hit_count=0,
            )
            session.add(golden)
            await session.flush()
            await _sync_golden_vector(session, embedding_provider, golden)
            await record_admin_audit(
                session,
                actor=current_user,
                action="golden_sql.create",
                target_type="golden_sql",
                target_id=golden.id,
                detail={"knowledge_base_id": body.knowledge_base_id},
            )
        await session.refresh(golden)
        query_cache.invalidate_kb(body.knowledge_base_id)
        return _serialize_golden(golden, kb_name=scope.name)


@feedback_router.patch("/golden/{example_id}")
async def update_golden_sql_example(
    example_id: str,
    body: UpdateGoldenSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a Golden SQL example and re-sync its pgvector embedding."""
    async with db_manager.session() as session:
        async with session.begin():
            golden = await session.get(GoldenSqlExampleModel, example_id)
            if golden is None:
                raise HTTPException(status_code=404, detail="黄金案例不存在")
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(golden.knowledge_base_id)
            if scope is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            if not can_manage_kb(scope, current_user.id, current_user.is_admin):
                raise HTTPException(status_code=403, detail="仅管理员或知识库负责人可编辑黄金案例")

            if body.question is not None:
                golden.question = body.question.strip()
            if body.sql is not None:
                golden.sql = _validate_golden_sql(body.sql, scope, settings)
            if body.business_rule is not None:
                golden.business_rule = body.business_rule.strip()
            if body.is_active is not None:
                golden.is_active = body.is_active
            await _sync_golden_vector(session, embedding_provider, golden)
            await record_admin_audit(
                session,
                actor=current_user,
                action="golden_sql.update",
                target_type="golden_sql",
                target_id=golden.id,
                detail={"knowledge_base_id": golden.knowledge_base_id},
            )
        await session.refresh(golden)
        query_cache.invalidate_kb(golden.knowledge_base_id)
        return _serialize_golden(golden, kb_name=scope.name)


@feedback_router.delete("/golden/{example_id}")
async def delete_golden_sql_example(
    example_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a Golden SQL example and its vector entry."""
    async with db_manager.session() as session:
        async with session.begin():
            golden = await session.get(GoldenSqlExampleModel, example_id)
            if golden is None:
                raise HTTPException(status_code=404, detail="黄金案例不存在")
            repo = MetadataRepository(session)
            scope = await repo.get_knowledge_base_scope(golden.knowledge_base_id)
            if scope is not None and not can_manage_kb(scope, current_user.id, current_user.is_admin):
                raise HTTPException(status_code=403, detail="仅管理员或知识库负责人可删除黄金案例")
            await session.execute(
                delete(MetadataVectorModel).where(
                    MetadataVectorModel.entity_type == "few_shot",
                    MetadataVectorModel.entity_id == example_id,
                )
            )
            kb_id = golden.knowledge_base_id
            await session.delete(golden)
            await record_admin_audit(
                session,
                actor=current_user,
                action="golden_sql.delete",
                target_type="golden_sql",
                target_id=example_id,
                detail={"knowledge_base_id": kb_id},
            )
    query_cache.invalidate_kb(kb_id)
    return {"status": "ok"}
