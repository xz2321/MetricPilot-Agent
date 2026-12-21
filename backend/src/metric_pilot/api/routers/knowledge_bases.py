"""Knowledge base listing, catalog, rename, and delete endpoints."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from metric_pilot.api.dependencies import (
    get_current_user,
    get_db_manager,
    get_embedding_provider,
    get_metadata_repository,
    require_admin,
)
from metric_pilot.api.schemas import KnowledgeBaseSummary
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import KnowledgeBaseModel
from metric_pilot.db.repositories import MetadataRepository, can_access_kb, can_manage_kb
from metric_pilot.ingestion.enricher import DraftReviewPayload
from metric_pilot.ingestion.publisher import (
    delete_knowledge_base,
    get_knowledge_base_editor_payload,
    update_knowledge_base_atomically,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.security.auth import CurrentUser

kb_router = APIRouter(prefix="/api/knowledge-bases", tags=["knowledge-bases"])


class KnowledgeBaseRenameRequest(BaseModel):
    """Payload for renaming a knowledge base."""

    name: str = Field(..., min_length=1, max_length=128)


class KnowledgeBaseVisibilityRequest(BaseModel):
    """Admin payload for switching a knowledge base between public and private."""

    visibility: Literal["public", "private"]


async def _require_kb_read(
    repo: MetadataRepository, kb_id: str, user: CurrentUser
) -> None:
    scope = await repo.get_knowledge_base_scope(kb_id)
    if scope is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    if not can_access_kb(scope, user.id, user.is_admin):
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
    )
    return [KnowledgeBaseSummary(**item) for item in items]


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
) -> dict[str, str]:
    """Toggle a knowledge base between public and private (admin only)."""
    del admin
    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, kb_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="知识库不存在")
            kb.visibility = body.visibility
    return {"id": kb_id, "visibility": body.visibility}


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
        return await update_knowledge_base_atomically(
            db_manager, embedding_provider, kb_id, body
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="知识库不存在") from exc
    except ValueError as exc:
        msg = str(exc)
        status_code = 409 if "已存在" in msg else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"更新知识库失败: {exc}") from exc
