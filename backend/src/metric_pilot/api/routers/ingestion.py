"""Endpoints for Excel/CSV ingestion jobs, draft review/publish, and external datasources."""

import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_db_manager,
    get_embedding_provider,
    get_external_db_connector,
    get_job_runner,
    get_llm,
)
from metric_pilot.config.errors import format_external_db_error
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import (
    ExternalDbConfig,
    ExternalDbConnector,
    build_sqlalchemy_uri,
)
from metric_pilot.datasources.file_parser import MAX_UPLOAD_BYTES, slugify_identifier
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    DataSourceModel,
    IngestionDraftModel,
    KnowledgeBaseModel,
    TableMetaModel,
)
from metric_pilot.ingestion.enricher import DraftReviewPayload, enrich_profiles_with_llm
from metric_pilot.ingestion.job_runner import IngestionJobRunner
from metric_pilot.ingestion.profiler import TableProfile, recommend_joins
from metric_pilot.ingestion.publisher import (
    discard_draft,
    get_knowledge_base_editor_payload,
    publish_draft_atomically,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.security.crypto import SecretBox
from metric_pilot.security.sql_guard import validate_identifier

ingestion_router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])
datasource_router = APIRouter(prefix="/api/datasources", tags=["datasources"])


class ExternalDraftRequest(BaseModel):
    """Request to introspect selected external tables and generate a review draft."""

    tables: list[str] = Field(..., min_length=1)
    knowledge_base_id: str | None = Field(default=None, max_length=64)
    knowledge_base_name: str | None = Field(default=None, max_length=128)


@ingestion_router.post("/upload", status_code=202)
async def upload_data_file(
    file: Annotated[UploadFile, File(description="Excel (.xlsx) or CSV (.csv) file")],
    job_runner: Annotated[IngestionJobRunner, Depends(get_job_runner)],
    knowledge_base_id: Annotated[str | None, Form()] = None,
    knowledge_base_name: Annotated[str | None, Form()] = None,
) -> dict[str, Any]:
    """Upload a .xlsx or .csv file and start a background profiling/enrichment job."""
    filename = file.filename or "dataset.csv"
    ext = Path(filename).suffix.lower()
    if ext not in {".xlsx", ".csv"}:
        await file.close()
        raise HTTPException(status_code=400, detail="仅支持 .xlsx 或 .csv 格式的数据文件")

    try:
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if not content or len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=400, detail="请上传非空文件，大小不超过 50 MB"
            )
        return await job_runner.submit_file_job(
            filename,
            content,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_name=knowledge_base_name,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()


@ingestion_router.get("/jobs")
async def list_jobs(
    job_runner: Annotated[IngestionJobRunner, Depends(get_job_runner)],
) -> list[dict[str, Any]]:
    """List recent background ingestion jobs."""
    return await job_runner.list_jobs()


@ingestion_router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    job_runner: Annotated[IngestionJobRunner, Depends(get_job_runner)],
) -> dict[str, Any]:
    """Fetch a single ingestion job's status and progress."""
    job = await job_runner.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="导入任务不存在")
    return job


@ingestion_router.post("/jobs/{job_id}/retry", status_code=202)
async def retry_job(
    job_id: str,
    job_runner: Annotated[IngestionJobRunner, Depends(get_job_runner)],
) -> dict[str, Any]:
    """Retry a failed ingestion job using its saved file."""
    try:
        return await job_runner.retry_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@ingestion_router.get("/drafts")
async def list_drafts(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    include_published: bool = False,
) -> list[dict[str, Any]]:
    """List review drafts ordered by latest update (pending drafts only by default)."""
    async with db_manager.session() as session:
        stmt = select(IngestionDraftModel)
        if not include_published:
            stmt = stmt.where(IngestionDraftModel.status == "pending_review")
        rows = (
            await session.execute(
                stmt.order_by(desc(IngestionDraftModel.updated_at)).limit(50)
            )
        ).scalars().all()
        return [
            {
                "draft_id": row.id,
                "source_kind": row.source_kind,
                "source_name": row.source_name,
                "datasource_id": row.datasource_id,
                "knowledge_base_id": row.knowledge_base_id,
                "knowledge_base_name": row.knowledge_base_name,
                "status": row.status,
                "created_at": row.created_at.isoformat(),
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
        ]


@ingestion_router.get("/drafts/{draft_id}")
async def get_draft(
    draft_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Return full editable draft payload for human review."""
    async with db_manager.session() as session:
        row = await session.get(IngestionDraftModel, draft_id)
        if row is None:
            raise HTTPException(status_code=404, detail="草稿不存在")
        return {
            "draft_id": row.id,
            "source_kind": row.source_kind,
            "source_name": row.source_name,
            "datasource_id": row.datasource_id,
            "status": row.status,
            **dict(row.draft_json or {}),
        }


@ingestion_router.put("/drafts/{draft_id}")
async def update_draft(
    draft_id: str,
    payload: DraftReviewPayload,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Persist human review edits on a draft before publishing."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(IngestionDraftModel, draft_id)
            if row is None:
                raise HTTPException(status_code=404, detail="草稿不存在")
            row.knowledge_base_id = payload.knowledge_base_id
            row.knowledge_base_name = payload.knowledge_base_name
            row.draft_json = payload.model_dump()
            status = row.status
    return {"draft_id": draft_id, "status": status, **payload.model_dump()}


@ingestion_router.post("/drafts/{draft_id}/publish")
async def publish_draft(
    draft_id: str,
    payload: DraftReviewPayload,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> dict[str, Any]:
    """Atomically publish a reviewed draft into app metadata, vectors, and enum index."""
    try:
        return await publish_draft_atomically(
            db_manager, embedding_provider, draft_id, payload
        )
    except ValueError as exc:
        msg = str(exc)
        status_code = 409 if "已存在" in msg else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"发布知识库失败: {exc}") from exc


@ingestion_router.delete("/drafts/{draft_id}")
async def delete_draft_endpoint(
    draft_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Discard a draft and drop only its staged upload tables."""
    deleted = await discard_draft(db_manager, draft_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="草稿不存在")
    return {"status": "ok"}


def _sanitize_datasource(row: DataSourceModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind,
        "dialect": row.dialect,
        "schema_name": row.schema_name,
        "is_read_only": row.is_read_only,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@datasource_router.post("/test")
async def test_external_datasource(
    body: ExternalDbConfig,
    connector: Annotated[ExternalDbConnector, Depends(get_external_db_connector)],
) -> dict[str, Any]:
    """Test connectivity to an external PostgreSQL or MySQL database."""
    uri = build_sqlalchemy_uri(body)
    try:
        return await connector.test_connection(uri, body.dialect)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=format_external_db_error(
                exc, dialect=body.dialect, operation="连接数据库"
            ),
        ) from exc


@datasource_router.post("", status_code=201)
async def create_external_datasource(
    body: ExternalDbConfig,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Save an external database datasource with Fernet-encrypted credentials."""
    default_schema = body.database if body.dialect == "mysql" else "public"
    schema_name = validate_identifier((body.schema_name or default_schema).strip())
    uri = build_sqlalchemy_uri(body)
    encrypted_uri = SecretBox(settings.app_secret_key).encrypt(uri)

    ds_id = f"ext_{slugify_identifier(body.name, prefix='ds')[:32]}_{uuid.uuid4().hex[:6]}"
    async with db_manager.session() as session:
        async with session.begin():
            row = DataSourceModel(
                id=ds_id,
                name=body.name.strip(),
                kind=f"external_{body.dialect}",
                dialect=body.dialect,
                schema_name=schema_name,
                connection_uri_encrypted=encrypted_uri,
                is_read_only=True,
            )
            session.add(row)
        await session.refresh(row)
        return _sanitize_datasource(row)


@datasource_router.get("")
async def list_datasources(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> list[dict[str, Any]]:
    """List registered datasources without exposing credentials."""
    async with db_manager.session() as session:
        rows = (
            await session.execute(
                select(DataSourceModel).order_by(DataSourceModel.created_at)
            )
        ).scalars().all()
        return [_sanitize_datasource(row) for row in rows]


@datasource_router.get("/{ds_id}/tables")
async def list_external_tables(
    ds_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    connector: Annotated[ExternalDbConnector, Depends(get_external_db_connector)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> list[dict[str, Any]]:
    """List tables and views available in an external datasource."""
    async with db_manager.session() as session:
        ds = await session.get(DataSourceModel, ds_id)
        if ds is None:
            raise HTTPException(status_code=404, detail="数据源不存在")
        if not ds.connection_uri_encrypted:
            raise HTTPException(status_code=400, detail="内置本地数据源不支持外部表浏览")
        uri = SecretBox(settings.app_secret_key).decrypt(ds.connection_uri_encrypted)
        dialect = ds.dialect
        schema_name = ds.schema_name

    try:
        return await connector.list_tables(uri, dialect, schema_name)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=format_external_db_error(
                exc, dialect=dialect, operation="读取表列表"
            ),
        ) from exc


@datasource_router.post("/{ds_id}/draft")
async def create_external_draft(
    ds_id: str,
    body: ExternalDraftRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    connector: Annotated[ExternalDbConnector, Depends(get_external_db_connector)],
    llm: Annotated[BaseChatModel, Depends(get_llm)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Introspect selected external tables, run profiler + LLM enricher, and save review draft."""
    target_kb_id = (body.knowledge_base_id or "").strip() or None
    target_kb_name = body.knowledge_base_name
    publish_mode = "create"

    async with db_manager.session() as session:
        ds = await session.get(DataSourceModel, ds_id)
        if ds is None:
            raise HTTPException(status_code=404, detail="数据源不存在")
        if not ds.connection_uri_encrypted:
            raise HTTPException(status_code=400, detail="该数据源未配置外部连接")
        if target_kb_id is not None:
            kb = await session.get(KnowledgeBaseModel, target_kb_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="目标知识库不存在")
            if kb.datasource_id != ds_id:
                raise HTTPException(
                    status_code=400, detail="目标知识库关联的数据源与当前外部数据源不一致"
                )
            existing_tbls = set(
                (
                    await session.execute(
                        select(TableMetaModel.name).where(
                            TableMetaModel.knowledge_base_id == target_kb_id
                        )
                    )
                ).scalars().all()
            )
            collisions = [t for t in body.tables if t in existing_tbls]
            if collisions:
                raise HTTPException(
                    status_code=409,
                    detail=f"数据表 {', '.join(collisions)} 已存在于目标知识库中",
                )
            target_kb_name = kb.name
            publish_mode = "append"
        uri = SecretBox(settings.app_secret_key).decrypt(ds.connection_uri_encrypted)
        ds_name = ds.name
        dialect = ds.dialect
        schema_name = ds.schema_name

    try:
        profiles = await connector.introspect_tables(uri, dialect, schema_name, body.tables)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=format_external_db_error(
                exc, dialect=dialect, operation="抓取表结构"
            ),
        ) from exc

    if not profiles:
        raise HTTPException(status_code=400, detail="未在目标数据源中找到所选数据表")

    if target_kb_id is not None:
        editor_payload = await get_knowledge_base_editor_payload(db_manager, target_kb_id)
        existing_profiles = (
            [TableProfile.model_validate(t) for t in editor_payload["tables"]]
            if editor_payload
            else []
        )
        new_names = {p.name for p in profiles}
        all_joins = recommend_joins([*existing_profiles, *profiles])
        joins = [
            j
            for j in all_joins
            if j.from_column.split(".", 1)[0] in new_names
            or j.to_column.split(".", 1)[0] in new_names
        ]
    else:
        joins = recommend_joins(profiles)

    review = await enrich_profiles_with_llm(
        profiles,
        joins,
        llm,
        source_name=ds_name,
        knowledge_base_id=target_kb_id,
        knowledge_base_name=target_kb_name,
        publish_mode=publish_mode,  # type: ignore[arg-type]
    )
    draft_id = uuid.uuid4().hex
    async with db_manager.session() as session:
        async with session.begin():
            session.add(
                IngestionDraftModel(
                    id=draft_id,
                    source_kind="external_db",
                    source_name=ds_name,
                    datasource_id=ds_id,
                    knowledge_base_id=review.knowledge_base_id,
                    knowledge_base_name=review.knowledge_base_name,
                    status="pending_review",
                    draft_json=review.model_dump(),
                    staging_tables_json=[],
                )
            )
    return {
        "draft_id": draft_id,
        "source_kind": "external_db",
        "datasource_id": ds_id,
        "status": "pending_review",
        **review.model_dump(),
    }


@datasource_router.delete("/{ds_id}")
async def delete_datasource(
    ds_id: str,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete an external datasource if no knowledge base references it."""
    async with db_manager.session() as session:
        async with session.begin():
            ds = await session.get(DataSourceModel, ds_id)
            if ds is None:
                raise HTTPException(status_code=404, detail="数据源不存在")
            if ds.kind == "local_dw":
                raise HTTPException(status_code=400, detail="不允许删除内置本地数据源")
            in_use = (
                await session.execute(
                    select(KnowledgeBaseModel.id).where(
                        KnowledgeBaseModel.datasource_id == ds_id
                    )
                )
            ).scalar_one_or_none()
            if in_use is not None:
                raise HTTPException(
                    status_code=409, detail="该数据源仍被知识库引用，请先删除对应知识库"
                )
            await session.delete(ds)
    return {"status": "ok"}
