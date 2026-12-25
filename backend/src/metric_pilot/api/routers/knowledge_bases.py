"""Knowledge base listing, catalog, rename, and delete endpoints."""

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_embedding_provider,
    get_fast_llm,
    get_metadata_repository,
    require_admin,
)
from metric_pilot.api.schemas import KnowledgeBaseSummary
from metric_pilot.cache.query_cache import query_cache
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.drift import inspect_kb_schema_drift, record_drift_alert_if_needed
from metric_pilot.datasources.file_parser import slugify_identifier
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    MetricMetaModel,
    SchemaDriftAlertModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb, can_manage_kb
from metric_pilot.ingestion.enricher import DraftReviewPayload
from metric_pilot.ingestion.metric_doc_extractor import (
    extract_candidate_metrics_from_text,
    extract_text_from_document,
)
from metric_pilot.ingestion.publisher import (
    delete_knowledge_base,
    get_knowledge_base_editor_payload,
    update_knowledge_base_atomically,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser

kb_router = APIRouter(prefix="/api/knowledge-bases", tags=["knowledge-bases"])


class KnowledgeBaseRenameRequest(BaseModel):
    """Payload for renaming a knowledge base."""

    name: str = Field(..., min_length=1, max_length=128)


class KnowledgeBaseVisibilityRequest(BaseModel):
    """Admin payload for switching a knowledge base between public, team, and private."""

    visibility: Literal["public", "team", "private"]
    department_ids: list[str] | None = None


async def _require_kb_read(
    repo: MetadataRepository, kb_id: str, user: CurrentUser
) -> None:
    scope = await repo.get_knowledge_base_scope(kb_id)
    if scope is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    if not can_access_kb(
        scope, user.id, user.is_admin, user_department_ids=user.department_ids
    ):
        raise HTTPException(status_code=403, detail="无权访问该私有知识库")


async def _require_kb_manage(
    repo: MetadataRepository, kb_id: str, user: CurrentUser
) -> None:
    scope = await repo.get_knowledge_base_scope(kb_id)
    if scope is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    if not can_manage_kb(scope, user.id, user.is_admin):
        raise HTTPException(status_code=403, detail="无权修改或删除该知识库")


@kb_router.get("", response_model=list[KnowledgeBaseSummary])
async def list_knowledge_bases(
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[KnowledgeBaseSummary]:
    """Return knowledge bases accessible to the current user."""
    items = await repo.list_knowledge_bases(
        user_id=current_user.id,
        is_admin=current_user.is_admin,
        user_department_ids=current_user.department_ids,
    )
    return [KnowledgeBaseSummary(**item) for item in items]


class MetricBatchItem(BaseModel):
    """Single candidate metric item confirmed by user for batch KB import."""

    name: str = Field(..., min_length=1, max_length=128)
    display_name: str = Field(default="", max_length=128)
    business_definition: str = Field(default="", max_length=2000)
    sql_expression: str = Field(default="", max_length=2000)
    synonyms: list[str] = Field(default_factory=list)
    caveats: str = Field(default="", max_length=1000)


class BatchMetricsRequest(BaseModel):
    """Batch upsert payload for metrics extracted from a specification document."""

    metrics: list[MetricBatchItem] = Field(default_factory=list, max_length=100)


@kb_router.get("/drift-alerts")
async def list_schema_drift_alerts(
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    only_unread: bool = Query(default=True),
) -> list[dict[str, Any]]:
    """Return schema drift alerts across knowledge bases accessible to the current user."""
    accessible = await repo.list_knowledge_bases(
        user_id=current_user.id,
        is_admin=current_user.is_admin,
        user_department_ids=current_user.department_ids,
    )
    accessible_ids = [item["id"] for item in accessible]
    if not accessible_ids and not current_user.is_admin:
        return []
    async with db_manager.session() as session:
        stmt = select(SchemaDriftAlertModel).order_by(desc(SchemaDriftAlertModel.created_at))
        if not current_user.is_admin:
            stmt = stmt.where(SchemaDriftAlertModel.knowledge_base_id.in_(accessible_ids))
        if only_unread:
            stmt = stmt.where(SchemaDriftAlertModel.is_acknowledged.is_(False))
        rows = (await session.execute(stmt.limit(50))).scalars().all()
    return [
        {
            "id": r.id,
            "knowledge_base_id": r.knowledge_base_id,
            "knowledge_base_name": r.knowledge_base_name,
            "severity": r.severity,
            "summary": r.summary,
            "drift": dict(r.drift_json or {}),
            "is_acknowledged": bool(r.is_acknowledged),
            "acknowledged_by": r.acknowledged_by,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


@kb_router.post("/drift-alerts/{alert_id}/ack")
async def acknowledge_schema_drift_alert(
    alert_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Mark a schema drift alert as acknowledged."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(SchemaDriftAlertModel, alert_id)
            if row is None:
                raise HTTPException(status_code=404, detail="告警记录不存在")
            scope = await repo.get_knowledge_base_scope(row.knowledge_base_id)
            if scope is not None and not can_access_kb(
                scope,
                current_user.id,
                current_user.is_admin,
                user_department_ids=current_user.department_ids,
            ):
                raise HTTPException(status_code=403, detail="无权操作该知识库告警")
            row.is_acknowledged = True
            row.acknowledged_by = current_user.username
            row.acknowledged_at = datetime.now(timezone.utc)
    return {"status": "ok"}


@kb_router.get("/{kb_id}/catalog")
async def get_knowledge_base_catalog(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return tables and business metrics registered in a knowledge base."""
    await _require_kb_read(repo, kb_id, current_user)
    catalog = await repo.get_knowledge_base_catalog(kb_id)
    if catalog is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return catalog


@kb_router.patch("/{kb_id}/visibility")
async def set_knowledge_base_visibility(
    kb_id: str,
    body: KnowledgeBaseVisibilityRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Toggle a knowledge base between public, team (departments), and private (admin only)."""
    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, kb_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="知识库不存在")
            kb.visibility = body.visibility
            if body.department_ids is not None:
                await session.execute(
                    delete(KnowledgeBaseDepartmentModel).where(
                        KnowledgeBaseDepartmentModel.knowledge_base_id == kb_id
                    )
                )
                for did in dict.fromkeys(d.strip() for d in body.department_ids if d and d.strip()):
                    session.add(
                        KnowledgeBaseDepartmentModel(
                            knowledge_base_id=kb_id, department_id=did
                        )
                    )
            await record_admin_audit(
                session,
                actor=admin,
                action="kb.visibility",
                target_type="knowledge_base",
                target_id=kb_id,
                detail={"visibility": body.visibility, "department_ids": list(body.department_ids or [])},
            )
    return {
        "id": kb_id,
        "visibility": body.visibility,
        "department_ids": list(body.department_ids or []),
    }


@kb_router.post("/{kb_id}/check-drift")
async def check_knowledge_base_schema_drift(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Inspect live database schema and report drifted tables/columns for a KB."""
    await _require_kb_manage(repo, kb_id, current_user)
    try:
        report = await inspect_kb_schema_drift(db_manager, settings, kb_id)
        if report.get("has_drift"):
            await record_drift_alert_if_needed(db_manager, settings, kb_id, report)
        return report
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"表结构巡检失败：{exc}") from exc


@kb_router.patch("/{kb_id}")
async def rename_knowledge_base(
    kb_id: str,
    body: KnowledgeBaseRenameRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Rename a knowledge base while preventing duplicate names."""
    await _require_kb_manage(repo, kb_id, current_user)
    new_name = body.name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="知识库名称不能为空")
    if await repo.knowledge_base_name_exists(new_name, excluding_id=kb_id):
        raise HTTPException(status_code=409, detail="知识库名称已存在，请使用其他名称")
    renamed = await repo.rename_knowledge_base(kb_id, new_name)
    if not renamed:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return {"id": kb_id, "name": new_name}


@kb_router.post("/{kb_id}/extract-metrics")
async def extract_metrics_from_document(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    fast_llm: Annotated[BaseChatModel, Depends(get_fast_llm)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Parse an uploaded .md/.txt/.pdf/.docx metric spec document into candidate KB metrics."""
    await _require_kb_manage(repo, kb_id, current_user)
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文档大小不能超过 10 MB")
    filename = file.filename or "metrics.md"
    try:
        text = extract_text_from_document(filename, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    catalog = await repo.get_knowledge_base_catalog(kb_id)
    if catalog is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    candidates = await extract_candidate_metrics_from_text(text, catalog, llm=fast_llm)
    return {
        "filename": filename,
        "text_length": len(text),
        "candidates": candidates,
    }


@kb_router.post("/{kb_id}/metrics/batch")
async def batch_save_kb_metrics(
    kb_id: str,
    body: BatchMetricsRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, int]:
    """Upsert reviewed metric definitions into a KB and refresh their vector embeddings."""
    await _require_kb_manage(repo, kb_id, current_user)
    if not body.metrics:
        return {"added": 0, "updated": 0, "total": 0}

    added = 0
    updated = 0
    saved_rows: list[MetricMetaModel] = []
    async with db_manager.session() as session:
        async with session.begin():
            existing_rows = (
                await session.execute(
                    select(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == kb_id)
                )
            ).scalars().all()
            by_name = {m.name.lower(): m for m in existing_rows}

            for idx, item in enumerate(body.metrics):
                code = slugify_identifier(item.name.strip(), prefix=f"metric_{idx + 1}")
                display = (item.display_name or item.name).strip()[:128]
                defn = item.business_definition.strip()
                caveat = item.caveats.strip()
                full_desc = f"{defn}（注意：{caveat}）" if caveat and defn else (defn or caveat)
                expr = item.sql_expression.strip()
                syns = list(
                    dict.fromkeys(
                        s.strip()
                        for s in [display, *item.synonyms]
                        if s and s.strip() and s.strip().lower() != code.lower()
                    )
                )
                existing = by_name.get(code.lower())
                if existing is not None:
                    existing.description = full_desc
                    existing.formula_sql = expr
                    existing.aliases = syns
                    saved_rows.append(existing)
                    updated += 1
                else:
                    row = MetricMetaModel(
                        id=f"met_{kb_id}_{code}"[:128],
                        knowledge_base_id=kb_id,
                        name=code,
                        description=full_desc,
                        formula_sql=expr,
                        aliases=syns,
                        dependent_columns=[],
                        is_default=False,
                    )
                    session.add(row)
                    by_name[code.lower()] = row
                    saved_rows.append(row)
                    added += 1

            await session.flush()
            texts = [
                f"指标：{m.name}\n别名：{','.join(m.aliases or [])}\n"
                f"口径：{m.description}\n公式：{m.formula_sql}"
                for m in saved_rows
            ]
            embeddings: list[list[float]] = []
            try:
                embeddings = await embedding_provider.embed_texts(texts)
            except Exception:
                embeddings = []

            for i, m in enumerate(saved_rows):
                await session.execute(
                    delete(MetadataVectorModel).where(
                        MetadataVectorModel.entity_type == "metric",
                        MetadataVectorModel.entity_id == m.id,
                    )
                )
                vec = embeddings[i] if i < len(embeddings) else None
                if vec is not None:
                    session.add(
                        MetadataVectorModel(
                            id=f"vec_metric_{m.id}"[:256],
                            knowledge_base_id=kb_id,
                            entity_type="metric",
                            entity_id=m.id,
                            table_name="",
                            content=texts[i],
                            embedding=vec,
                            metadata_json={"metric_name": m.name},
                        )
                    )

            await record_admin_audit(
                session,
                actor=current_user,
                action="kb.metrics_batch",
                target_type="knowledge_base",
                target_id=kb_id,
                detail={"added": added, "updated": updated},
            )

    query_cache.invalidate_kb(kb_id)
    return {"added": added, "updated": updated, "total": added + updated}


@kb_router.delete("/{kb_id}")
async def remove_knowledge_base(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete a knowledge base and drop only its managed upload tables."""
    await _require_kb_manage(repo, kb_id, current_user)
    deleted = await delete_knowledge_base(db_manager, kb_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="知识库不存在")
    async with db_manager.session() as session:
        async with session.begin():
            await record_admin_audit(
                session,
                actor=current_user,
                action="kb.delete",
                target_type="knowledge_base",
                target_id=kb_id,
                detail={},
            )
    query_cache.invalidate_kb(kb_id)
    return {"status": "ok"}


@kb_router.get("/{kb_id}/editor")
async def get_kb_editor(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return full editable tables, columns, joins, and metrics for an existing KB."""
    await _require_kb_manage(repo, kb_id, current_user)
    payload = await get_knowledge_base_editor_payload(db_manager, kb_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return payload


@kb_router.put("/{kb_id}/editor")
async def save_kb_editor(
    kb_id: str,
    body: DraftReviewPayload,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Atomically update a published KB's metadata, metrics, managed types, and vectors."""
    await _require_kb_manage(repo, kb_id, current_user)
    try:
        res = await update_knowledge_base_atomically(
            db_manager, embedding_provider, kb_id, body
        )
        query_cache.invalidate_kb(kb_id)
        return res
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="知识库不存在") from exc
    except ValueError as exc:
        msg = str(exc)
        status_code = 409 if "已存在" in msg else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"更新知识库失败: {exc}") from exc
