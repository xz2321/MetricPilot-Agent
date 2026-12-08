"""Knowledge base listing, catalog, rename, and delete endpoints."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from metric_pilot.api.dependencies import (
    get_db_manager,
    get_embedding_provider,
    get_metadata_repository,
)
from metric_pilot.api.schemas import KnowledgeBaseSummary
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.repositories import MetadataRepository
from metric_pilot.ingestion.enricher import DraftReviewPayload
from metric_pilot.ingestion.publisher import (
    delete_knowledge_base,
    get_knowledge_base_editor_payload,
    update_knowledge_base_atomically,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider

kb_router = APIRouter(prefix="/api/knowledge-bases", tags=["knowledge-bases"])


class KnowledgeBaseRenameRequest(BaseModel):
    """Payload for renaming a knowledge base."""

    name: str = Field(..., min_length=1, max_length=128)


@kb_router.get("", response_model=list[KnowledgeBaseSummary])
async def list_knowledge_bases(
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> list[KnowledgeBaseSummary]:
    """Return all available knowledge bases."""
    items = await repo.list_knowledge_bases()
    return [KnowledgeBaseSummary(**item) for item in items]


@kb_router.get("/{kb_id}/catalog")
async def get_knowledge_base_catalog(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> dict[str, Any]:
    """Return tables and business metrics registered in a knowledge base."""
    catalog = await repo.get_knowledge_base_catalog(kb_id)
    if catalog is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return catalog


@kb_router.patch("/{kb_id}")
async def rename_knowledge_base(
    kb_id: str,
    body: KnowledgeBaseRenameRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
) -> dict[str, str]:
    """Rename a knowledge base while preventing duplicate names."""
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
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete a knowledge base and drop only its managed upload tables."""
    deleted = await delete_knowledge_base(db_manager, kb_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return {"status": "ok"}


@kb_router.get("/{kb_id}/editor")
async def get_kb_editor(
    kb_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Return full editable tables, columns, joins, and metrics for an existing KB."""
    payload = await get_knowledge_base_editor_payload(db_manager, kb_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return payload


@kb_router.put("/{kb_id}/editor")
async def save_kb_editor(
    kb_id: str,
    body: DraftReviewPayload,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> dict[str, Any]:
    """Atomically update a published KB's metadata, metrics, managed types, and vectors."""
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
