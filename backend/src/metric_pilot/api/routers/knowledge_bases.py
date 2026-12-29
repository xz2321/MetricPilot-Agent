"""Knowledge base listing, catalog, rename, and delete endpoints."""

import uuid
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
    ColumnMetaModel,
    GoldenSqlExampleModel,
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    MetricMetaModel,
    MetricVersionModel,
    SchemaDriftAlertModel,
    TableMetaModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb, can_manage_kb
from metric_pilot.ingestion.enricher import DraftReviewPayload
from metric_pilot.ingestion.metric_doc_extractor import (
    extract_candidate_metrics_from_text,
    extract_text_from_document,
)
from metric_pilot.ingestion.metric_versions import record_metric_version
from metric_pilot.ingestion.publisher import (
    delete_knowledge_base,
    get_knowledge_base_editor_payload,
    update_knowledge_base_atomically,
)
from metric_pilot.retrieval.embeddings import EmbeddingProvider
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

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


class RouteKbRequest(BaseModel):
    """Payload for zero-LLM smart knowledge base auto-routing."""

    query: str = Field(..., min_length=1, max_length=2000)
    current_kb_id: str | None = Field(default=None, max_length=64)


def _extract_route_tokens(text: str) -> set[str]:
    import re as _re

    lowered = (text or "").lower()
    tokens: set[str] = set()
    for word in _re.findall(r"[a-z0-9_]{2,}", lowered):
        tokens.add(word)
    for chunk in _re.findall(r"[\u4e00-\u9fff]{2,}", lowered):
        tokens.add(chunk)
        for i in range(len(chunk) - 1):
            tokens.add(chunk[i : i + 2])
    return tokens


def score_kb_for_query(query: str, catalog: dict[str, Any]) -> tuple[float, list[str]]:
    """Deterministically score how well a knowledge base matches a user query."""
    q_tokens = _extract_route_tokens(query)
    if not q_tokens:
        return 0.0, []
    q_lower = query.lower()

    kb_name = str(catalog.get("name") or "")
    kb_desc = str(catalog.get("description") or "")
    weighted_hits: list[tuple[float, str]] = []

    def _check_phrase(phrase: str, weight: float, label: str) -> None:
        clean = phrase.strip()
        if len(clean) < 2:
            return
        if clean.lower() in q_lower:
            weighted_hits.append((weight, label))
            return
        p_tokens = _extract_route_tokens(clean)
        overlap = q_tokens & p_tokens
        if overlap:
            ratio = len(overlap) / max(1, min(len(p_tokens), 4))
            weighted_hits.append((weight * 0.45 * min(1.0, ratio), label))

    _check_phrase(kb_name, 3.0, f"库名:{kb_name}")
    _check_phrase(kb_desc, 1.5, "库描述")

    for metric in catalog.get("metrics") or []:
        mname = str(metric.get("name") or "")
        _check_phrase(mname, 3.2, f"指标:{mname}")
        for alias in metric.get("aliases") or []:
            _check_phrase(str(alias), 2.8, f"指标:{mname}")
        _check_phrase(str(metric.get("description") or ""), 1.0, f"指标:{mname}")

    for tbl in catalog.get("tables") or []:
        tname = str(tbl.get("name") or "")
        _check_phrase(tname, 2.2, f"表:{tname}")
        _check_phrase(str(tbl.get("description") or ""), 1.2, f"表:{tname}")
        for col in tbl.get("columns") or []:
            cdesc = str(col.get("description") or "")
            cname = str(col.get("name") or "")
            _check_phrase(cname, 1.4, f"字段:{cname}")
            _check_phrase(cdesc, 1.6, f"字段:{cdesc[:12]}")

    if not weighted_hits:
        return 0.0, []
    weighted_hits.sort(key=lambda item: item[0], reverse=True)
    raw_score = sum(w for w, _ in weighted_hits[:6])
    seen: list[str] = []
    for _, lbl in weighted_hits:
        if lbl not in seen:
            seen.append(lbl)
        if len(seen) >= 3:
            break
    return round(raw_score, 3), seen


@kb_router.post("/route")
async def route_knowledge_base(
    body: RouteKbRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Recommend the best matching accessible knowledge base for a natural-language question."""
    accessible = await repo.list_knowledge_bases(
        user_id=current_user.id,
        is_admin=current_user.is_admin,
        user_department_ids=current_user.department_ids,
    )
    if not accessible:
        raise HTTPException(status_code=404, detail="当前账号无可用知识库")

    scored: list[dict[str, Any]] = []
    for item in accessible:
        kb_id = str(item["id"])
        catalog = await repo.get_knowledge_base_catalog(kb_id)
        if catalog is None:
            continue
        score, hits = score_kb_for_query(body.query, catalog)
        scored.append(
            {
                "kb_id": kb_id,
                "kb_name": str(item["name"]),
                "score": score,
                "hits": hits,
            }
        )

    scored.sort(key=lambda x: x["score"], reverse=True)
    top = scored[0] if scored else {"kb_id": accessible[0]["id"], "kb_name": accessible[0]["name"], "score": 0.0, "hits": []}
    total_top = top["score"]
    second = scored[1]["score"] if len(scored) > 1 else 0.0
    if total_top <= 0.0:
        confidence = 0.0
    else:
        margin = max(0.0, total_top - second)
        confidence = round(min(1.0, (total_top / 6.0) * 0.65 + (margin / max(total_top, 1.0)) * 0.35), 3)

    current_id = (body.current_kb_id or "").strip()
    current_entry = next((s for s in scored if s["kb_id"] == current_id), None)
    current_score = current_entry["score"] if current_entry else 0.0
    switched = bool(
        current_id
        and top["kb_id"] != current_id
        and total_top >= 2.2
        and total_top > current_score * 1.35 + 0.8
    )

    return {
        "recommended_kb_id": top["kb_id"],
        "recommended_kb_name": top["kb_name"],
        "confidence": confidence,
        "reason": "、".join(top["hits"]) if top["hits"] else "无明显关键词匹配，保持当前库",
        "switched": switched,
        "candidates": scored[:5],
    }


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

            await record_metric_version(
                session,
                kb_id,
                actor_username=current_user.username,
                change_note=f"批量导入/更新 {added + updated} 项指标",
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


class CreateSingleMetricRequest(BaseModel):
    """Create or update a single official metric (e.g. from SQL Workbench)."""

    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    formula_sql: str = Field(..., min_length=1, max_length=8000)
    aliases: list[str] = Field(default_factory=list)
    change_note: str = Field(default="", max_length=500)


@kb_router.post("/{kb_id}/metrics", status_code=201)
async def upsert_single_kb_metric(
    kb_id: str,
    body: CreateSingleMetricRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Upsert a single official metric, record a version snapshot, and refresh cache/vectors."""
    await _require_kb_manage(repo, kb_id, current_user)
    clean_name = body.name.strip()
    clean_sql = body.formula_sql.strip()
    clean_desc = body.description.strip() or clean_name
    clean_aliases = [a.strip() for a in body.aliases if a and a.strip()][:20]

    action_label = "created"
    async with db_manager.session() as session:
        async with session.begin():
            existing = (
                await session.execute(
                    select(MetricMetaModel).where(
                        MetricMetaModel.knowledge_base_id == kb_id,
                        MetricMetaModel.name == clean_name,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                existing.description = clean_desc
                existing.formula_sql = clean_sql
                if clean_aliases:
                    existing.aliases = clean_aliases
                mrow = existing
                action_label = "updated"
            else:
                slug = slugify_identifier(clean_name, prefix="m")[:40]
                mrow = MetricMetaModel(
                    id=f"met_{kb_id}_{slug}_{uuid.uuid4().hex[:6]}"[:128],
                    knowledge_base_id=kb_id,
                    name=clean_name,
                    aliases=clean_aliases,
                    description=clean_desc,
                    formula_sql=clean_sql,
                    dependent_columns=[],
                    is_default=False,
                )
                session.add(mrow)
            await session.flush()

            embed_text = (
                f"指标：{mrow.name}\n别名：{','.join(mrow.aliases or [])}\n"
                f"口径：{mrow.description}\n公式：{mrow.formula_sql}"
            )
            try:
                vecs = await embedding_provider.embed_texts([embed_text])
            except Exception:
                vecs = []
            await session.execute(
                delete(MetadataVectorModel).where(
                    MetadataVectorModel.entity_type == "metric",
                    MetadataVectorModel.entity_id == mrow.id,
                )
            )
            if vecs:
                session.add(
                    MetadataVectorModel(
                        id=f"vec_metric_{mrow.id}"[:256],
                        knowledge_base_id=kb_id,
                        entity_type="metric",
                        entity_id=mrow.id,
                        table_name="",
                        content=embed_text,
                        embedding=vecs[0],
                        metadata_json={"metric_name": mrow.name},
                    )
                )

            ver = await record_metric_version(
                session,
                kb_id,
                actor_username=current_user.username,
                change_note=body.change_note.strip()
                or f"{'新增' if action_label == 'created' else '更新'}指标「{clean_name}」",
            )
            await record_admin_audit(
                session,
                actor=current_user,
                action="kb.metric_upsert",
                target_type="knowledge_base",
                target_id=kb_id,
                detail={"metric": clean_name, "action": action_label, "version_no": ver.version_no},
            )
            result = {
                "id": mrow.id,
                "name": mrow.name,
                "description": mrow.description,
                "formula_sql": mrow.formula_sql,
                "aliases": list(mrow.aliases or []),
                "action": action_label,
                "version_no": ver.version_no,
            }

    query_cache.invalidate_kb(kb_id)
    return result


@kb_router.get("/{kb_id}/metric-versions")
async def list_metric_versions(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List immutable metric snapshot versions for a knowledge base."""
    await _require_kb_read(repo, kb_id, current_user)
    async with db_manager.session() as session:
        rows = (
            (
                await session.execute(
                    select(MetricVersionModel)
                    .where(MetricVersionModel.knowledge_base_id == kb_id)
                    .order_by(MetricVersionModel.version_no.desc())
                    .limit(50)
                )
            )
            .scalars()
            .all()
        )
    return [
        {
            "id": r.id,
            "knowledge_base_id": r.knowledge_base_id,
            "version_no": r.version_no,
            "actor_username": r.actor_username,
            "change_note": r.change_note,
            "diff_summary": r.diff_summary,
            "metric_count": len(r.metrics_snapshot_json or []),
            "metrics": list(r.metrics_snapshot_json or []),
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


@kb_router.post("/{kb_id}/metric-versions/{version_id}/rollback")
async def rollback_metric_version(
    kb_id: str,
    version_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Restore official metrics of a knowledge base to a historical snapshot version."""
    await _require_kb_manage(repo, kb_id, current_user)
    async with db_manager.session() as session:
        async with session.begin():
            target = await session.get(MetricVersionModel, version_id)
            if target is None or target.knowledge_base_id != kb_id:
                raise HTTPException(status_code=404, detail="目标口径版本不存在")
            snapshot = list(target.metrics_snapshot_json or [])

            await session.execute(
                delete(MetadataVectorModel).where(
                    MetadataVectorModel.knowledge_base_id == kb_id,
                    MetadataVectorModel.entity_type == "metric",
                )
            )
            await session.execute(
                delete(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == kb_id)
            )
            await session.flush()

            restored_rows: list[MetricMetaModel] = []
            for idx, item in enumerate(snapshot):
                mname = str(item.get("name") or "").strip()
                if not mname:
                    continue
                mid = str(item.get("id") or "").strip() or (
                    f"met_{kb_id}_{slugify_identifier(mname, prefix=f'm_{idx}')[:40]}_{uuid.uuid4().hex[:4]}"[:128]
                )
                row = MetricMetaModel(
                    id=mid,
                    knowledge_base_id=kb_id,
                    name=mname,
                    aliases=list(item.get("aliases") or []),
                    description=str(item.get("description") or mname),
                    formula_sql=str(item.get("formula_sql") or ""),
                    dependent_columns=list(item.get("dependent_columns") or []),
                    is_default=bool(item.get("is_default", False)),
                )
                session.add(row)
                restored_rows.append(row)
            await session.flush()

            if restored_rows:
                texts = [
                    f"指标：{m.name}\n别名：{','.join(m.aliases or [])}\n"
                    f"口径：{m.description}\n公式：{m.formula_sql}"
                    for m in restored_rows
                ]
                try:
                    embeddings = await embedding_provider.embed_texts(texts)
                except Exception:
                    embeddings = []
                for idx, m in enumerate(restored_rows):
                    if idx < len(embeddings):
                        session.add(
                            MetadataVectorModel(
                                id=f"vec_metric_{m.id}"[:256],
                                knowledge_base_id=kb_id,
                                entity_type="metric",
                                entity_id=m.id,
                                table_name="",
                                content=texts[idx],
                                embedding=embeddings[idx],
                                metadata_json={"metric_name": m.name},
                            )
                        )

            new_ver = await record_metric_version(
                session,
                kb_id,
                actor_username=current_user.username,
                change_note=f"回滚至 v{target.version_no}",
            )
            await record_admin_audit(
                session,
                actor=current_user,
                action="kb.metric_rollback",
                target_type="knowledge_base",
                target_id=kb_id,
                detail={
                    "target_version_no": target.version_no,
                    "new_version_no": new_ver.version_no,
                    "restored_count": len(restored_rows),
                },
            )
            result = {
                "status": "rolled_back",
                "target_version_no": target.version_no,
                "new_version_no": new_ver.version_no,
                "restored_count": len(restored_rows),
            }

    query_cache.invalidate_kb(kb_id)
    return result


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


class KbBundleGoldenSqlItem(BaseModel):
    """Portable golden SQL example inside an exported/imported KB metadata bundle."""

    question: str = Field(..., min_length=1, max_length=1000)
    sql: str = Field(..., min_length=1, max_length=8000)
    business_rule: str = Field(default="", max_length=2000)


class KbBundleImportRequest(BaseModel):
    """Metadata bundle payload for migrating/restoring KB descriptions, metrics, and golden SQL."""

    schema_version: int = 1
    knowledge_base_name: str | None = None
    knowledge_base_description: str | None = None
    tables: list[dict[str, Any]] = Field(default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    golden_sqls: list[KbBundleGoldenSqlItem] = Field(default_factory=list, max_length=200)


@kb_router.get("/{kb_id}/export-bundle")
async def export_kb_bundle(
    kb_id: str,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Export portable KB metadata (tables, columns, metrics, joins, and golden SQLs) as JSON."""
    await _require_kb_read(repo, kb_id, current_user)
    payload = await get_knowledge_base_editor_payload(db_manager, kb_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    async with db_manager.session() as session:
        golden_rows = (
            await session.execute(
                select(GoldenSqlExampleModel).where(
                    GoldenSqlExampleModel.knowledge_base_id == kb_id,
                    GoldenSqlExampleModel.is_active.is_(True),
                )
            )
        ).scalars().all()
    return {
        "schema_version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "knowledge_base_id": kb_id,
        "knowledge_base_name": payload.get("knowledge_base_name", ""),
        "knowledge_base_description": payload.get("knowledge_base_description", ""),
        "dialect": payload.get("dialect", "postgres"),
        "tables": payload.get("tables", []),
        "metrics": payload.get("metrics", []),
        "suggested_joins": payload.get("suggested_joins", []),
        "golden_sqls": [
            {
                "question": g.question,
                "sql": g.sql,
                "business_rule": g.business_rule or "",
            }
            for g in golden_rows
        ],
    }


@kb_router.post("/{kb_id}/import-bundle")
async def import_kb_bundle(
    kb_id: str,
    body: KbBundleImportRequest,
    repo: Annotated[MetadataRepository, Depends(get_metadata_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Import descriptions, aliases, metrics, and validated golden SQLs into an existing KB."""
    await _require_kb_manage(repo, kb_id, current_user)
    scope = await repo.get_knowledge_base_scope(kb_id)
    if scope is None:
        raise HTTPException(status_code=404, detail="知识库不存在")

    tables_updated = 0
    columns_updated = 0
    metrics_upserted = 0
    golden_imported = 0
    golden_skipped = 0

    async with db_manager.session() as session:
        async with session.begin():
            existing_tables = (
                await session.execute(
                    select(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id)
                )
            ).scalars().all()
            tbl_by_name = {t.name.lower(): t for t in existing_tables}
            existing_cols = (
                await session.execute(
                    select(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id)
                )
            ).scalars().all()
            col_by_key = {(c.table_id, c.name.lower()): c for c in existing_cols}

            for t_item in body.tables:
                tname = str(t_item.get("name") or "").strip().lower()
                trow = tbl_by_name.get(tname)
                if trow is None:
                    continue
                if t_item.get("description"):
                    trow.description = str(t_item["description"])[:1000]
                    tables_updated += 1
                for c_item in t_item.get("columns") or []:
                    cname = str(c_item.get("name") or "").strip().lower()
                    crow = col_by_key.get((trow.id, cname))
                    if crow is None:
                        continue
                    changed = False
                    if c_item.get("description"):
                        crow.description = str(c_item["description"])[:1000]
                        changed = True
                    if isinstance(c_item.get("aliases"), list):
                        crow.aliases = [
                            str(a).strip() for a in c_item["aliases"] if str(a).strip()
                        ][:20]
                        changed = True
                    if changed:
                        columns_updated += 1

            existing_metrics = (
                await session.execute(
                    select(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == kb_id)
                )
            ).scalars().all()
            metric_by_name = {m.name.lower(): m for m in existing_metrics}
            metric_rows_to_embed: list[MetricMetaModel] = []
            for m_item in body.metrics:
                mname = str(m_item.get("name") or "").strip()
                if not mname:
                    continue
                desc_val = str(m_item.get("description") or "").strip()
                formula_val = str(m_item.get("formula_sql") or "").strip()
                aliases_val = (
                    [str(a).strip() for a in m_item.get("aliases", []) if str(a).strip()][:20]
                    if isinstance(m_item.get("aliases"), list)
                    else []
                )
                dep_cols = (
                    [str(c).strip() for c in m_item.get("dependent_columns", []) if str(c).strip()]
                    if isinstance(m_item.get("dependent_columns"), list)
                    else []
                )
                mrow = metric_by_name.get(mname.lower())
                if mrow is None:
                    mrow = MetricMetaModel(
                        id=f"met_{kb_id}_{slugify_identifier(mname, prefix='m')[:40]}_{uuid.uuid4().hex[:6]}"[:128],
                        knowledge_base_id=kb_id,
                        name=mname,
                        aliases=aliases_val,
                        description=desc_val or mname,
                        formula_sql=formula_val,
                        dependent_columns=dep_cols,
                        is_default=bool(m_item.get("is_default", False)),
                    )
                    session.add(mrow)
                    metric_by_name[mname.lower()] = mrow
                else:
                    if desc_val:
                        mrow.description = desc_val
                    if formula_val:
                        mrow.formula_sql = formula_val
                    if aliases_val:
                        mrow.aliases = aliases_val
                    if dep_cols:
                        mrow.dependent_columns = dep_cols
                metric_rows_to_embed.append(mrow)
                metrics_upserted += 1

            if metric_rows_to_embed:
                texts = [
                    f"指标 {m.name}（别名: {', '.join(m.aliases or [])}）：{m.description}；公式: {m.formula_sql}"
                    for m in metric_rows_to_embed
                ]
                try:
                    embeddings = await embedding_provider.embed_texts(texts)
                except Exception:
                    embeddings = []
                for idx, m in enumerate(metric_rows_to_embed):
                    await session.execute(
                        delete(MetadataVectorModel).where(
                            MetadataVectorModel.entity_type == "metric",
                            MetadataVectorModel.entity_id == m.id,
                        )
                    )
                    vec = embeddings[idx] if idx < len(embeddings) else None
                    if vec is not None:
                        session.add(
                            MetadataVectorModel(
                                id=f"vec_metric_{m.id}"[:256],
                                knowledge_base_id=kb_id,
                                entity_type="metric",
                                entity_id=m.id,
                                table_name="",
                                content=texts[idx],
                                embedding=vec,
                                metadata_json={"metric_name": m.name},
                            )
                        )

            existing_golden = (
                await session.execute(
                    select(GoldenSqlExampleModel).where(
                        GoldenSqlExampleModel.knowledge_base_id == kb_id
                    )
                )
            ).scalars().all()
            existing_questions = {g.question.strip().lower() for g in existing_golden}
            dialect = (
                scope.dialect
                if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
                else "postgres"
            )
            for g in body.golden_sqls:
                q_text = g.question.strip()
                if not q_text or q_text.lower() in existing_questions:
                    golden_skipped += 1
                    continue
                try:
                    validated = validate_and_rewrite_sql(
                        g.sql,
                        dialect=dialect,  # type: ignore[arg-type]
                        allowed_tables=set(scope.allowed_tables),
                        allowed_schema=scope.schema_name,
                        max_rows=1000,
                    )
                    session.add(
                        GoldenSqlExampleModel(
                            id=f"gold_{uuid.uuid4().hex[:12]}",
                            knowledge_base_id=kb_id,
                            question=q_text,
                            sql=validated.sql,
                            business_rule=g.business_rule.strip(),
                            created_by=current_user.username,
                            is_active=True,
                        )
                    )
                    existing_questions.add(q_text.lower())
                    golden_imported += 1
                except Exception:
                    golden_skipped += 1

            if metrics_upserted > 0:
                try:
                    await record_metric_version(
                        session,
                        kb_id,
                        actor_username=current_user.username,
                        change_note=f"导入知识包更新 {metrics_upserted} 项指标",
                    )
                except Exception:
                    pass

            await record_admin_audit(
                session,
                actor=current_user,
                action="kb.import_bundle",
                target_type="knowledge_base",
                target_id=kb_id,
                detail={
                    "tables_updated": tables_updated,
                    "columns_updated": columns_updated,
                    "metrics_upserted": metrics_upserted,
                    "golden_sqls_imported": golden_imported,
                    "golden_sqls_skipped": golden_skipped,
                },
            )

    query_cache.invalidate_kb(kb_id)
    return {
        "tables_updated": tables_updated,
        "columns_updated": columns_updated,
        "metrics_upserted": metrics_upserted,
        "golden_sqls_imported": golden_imported,
        "golden_sqls_skipped": golden_skipped,
    }
