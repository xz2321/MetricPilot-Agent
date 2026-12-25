"""Async background job runner for file parsing, DW staging, profiling, and draft generation."""

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy import delete, desc, select, update

from metric_pilot.config.logging import get_logger
from metric_pilot.datasources.file_parser import parse_uploaded_file, slugify_identifier
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import IngestionDraftModel, IngestionJobModel, KnowledgeBaseModel
from metric_pilot.ingestion.enricher import enrich_profiles_with_llm
from metric_pilot.ingestion.profiler import TableProfile, profile_parsed_sheet, recommend_joins
from metric_pilot.ingestion.publisher import (
    LOCAL_DATASOURCE_ID,
    discard_draft,
    get_knowledge_base_editor_payload,
    stage_sheets_to_dw,
)

logger = get_logger(__name__)


def cleanup_expired_uploads(
    uploads_dir: Path,
    retention_hours: int,
    protected_paths: set[str] | None = None,
) -> int:
    """Remove uploaded temporary files older than retention_hours unless protected."""
    if retention_hours <= 0 or not uploads_dir.exists():
        return 0
    cutoff = time.time() - (float(retention_hours) * 3600.0)
    protected_resolved = {
        str(Path(p).resolve()) for p in (protected_paths or set()) if p
    }
    removed = 0
    for item in uploads_dir.iterdir():
        if not item.is_file():
            continue
        try:
            resolved = str(item.resolve())
            if resolved in protected_resolved:
                continue
            if item.stat().st_mtime < cutoff:
                item.unlink()
                removed += 1
        except OSError:
            continue
    return removed


class IngestionJobRunner:
    """Manage background file ingestion tasks with PostgreSQL persistence and retry support."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        llm: BaseChatModel | None,
        *,
        uploads_dir: Path | None = None,
        retention_hours: int = 72,
    ) -> None:
        self.db_manager = db_manager
        self.llm = llm
        default_dir = Path(__file__).resolve().parents[4] / "data" / "uploads"
        self.uploads_dir = uploads_dir or default_dir
        self.retention_hours = int(retention_hours)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cleanup_task: asyncio.Task[None] | None = None

    async def _run_retention_cleanup(self) -> int:
        protected: set[str] = set()
        try:
            async with self.db_manager.session() as session:
                rows = (
                    await session.execute(
                        select(IngestionJobModel.file_path).where(
                            IngestionJobModel.status.in_(["queued", "running", "failed"])
                        )
                    )
                ).scalars().all()
                protected = {str(p) for p in rows if p}
        except Exception:
            pass
        removed = cleanup_expired_uploads(
            self.uploads_dir, self.retention_hours, protected
        )
        if removed:
            logger.info("expired_uploads_cleaned", count=removed, retention_hours=self.retention_hours)
        return removed

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(6 * 3600)
            try:
                await self._run_retention_cleanup()
            except Exception as exc:
                logger.warning("upload_cleanup_loop_failed", error=str(exc))

    async def start(self) -> None:
        """Mark interrupted jobs as failed and purge succeeded jobs whose drafts were deleted."""
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        async with self.db_manager.session() as session:
            async with session.begin():
                await session.execute(
                    update(IngestionJobModel)
                    .where(IngestionJobModel.status.in_(["queued", "running"]))
                    .values(
                        status="failed",
                        stage="服务重启中断",
                        error_message="服务在任务执行期间重启，请点击重试继续导入。",
                    )
                )
                await session.execute(
                    delete(IngestionJobModel).where(
                        IngestionJobModel.status == "succeeded",
                        IngestionJobModel.draft_id.is_not(None),
                        ~IngestionJobModel.draft_id.in_(select(IngestionDraftModel.id)),
                    )
                )
        await self._run_retention_cleanup()
        if self.retention_hours > 0 and self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def stop(self) -> None:
        """Cancel and await active background ingestion tasks on shutdown."""
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            self._cleanup_task = None
        pending = list(self._tasks.values())
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()

    async def submit_file_job(
        self,
        filename: str,
        content: bytes,
        *,
        knowledge_base_id: str | None = None,
        knowledge_base_name: str | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist upload bytes, create job record, and schedule async ingestion."""
        if not content:
            raise ValueError("上传文件内容为空")
        ext = Path(filename).suffix.lower()
        if ext not in {".xlsx", ".csv"}:
            raise ValueError("仅支持 .xlsx 或 .csv 格式的数据文件")

        clean_kb_id = (knowledge_base_id or "").strip() or None
        if clean_kb_id is not None:
            async with self.db_manager.session() as session:
                kb = await session.get(KnowledgeBaseModel, clean_kb_id)
                if kb is None:
                    raise ValueError("目标知识库不存在")
                if kb.datasource_id != LOCAL_DATASOURCE_ID:
                    raise ValueError("外部数据库知识库不支持直接追加上传文件")

        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4().hex
        file_path = self.uploads_dir / f"{job_id}{ext}"
        await asyncio.to_thread(file_path.write_bytes, content)

        async with self.db_manager.session() as session:
            async with session.begin():
                job = IngestionJobModel(
                    id=job_id,
                    source_kind="file_upload",
                    filename=filename,
                    file_path=str(file_path),
                    knowledge_base_id=clean_kb_id,
                    knowledge_base_name=(knowledge_base_name or "").strip() or None,
                    owner_id=owner_id,
                    status="queued",
                    stage="已接收文件",
                    progress=5,
                )
                session.add(job)

            self._spawn(
                job_id,
                filename=filename,
                file_path=file_path,
                knowledge_base_id=clean_kb_id,
                knowledge_base_name=knowledge_base_name,
            )
        return await self.get_job(job_id) or {"id": job_id, "status": "queued"}

    async def retry_job(self, job_id: str) -> dict[str, Any]:
        """Re-enqueue a failed ingestion job from its saved upload file."""
        async with self.db_manager.session() as session:
            async with session.begin():
                job = await session.get(IngestionJobModel, job_id)
                if job is None:
                    raise ValueError("导入任务不存在")
                if job.status != "failed":
                    raise ValueError("仅支持重试失败的导入任务")
                if not job.file_path or not Path(job.file_path).exists():
                    raise ValueError("原始上传文件已丢失，请重新上传")

                job.status = "queued"
                job.stage = "重新排队"
                job.progress = 5
                job.error_message = None
                filename = job.filename
                file_path = Path(job.file_path)
                knowledge_base_id = job.knowledge_base_id
                knowledge_base_name = job.knowledge_base_name

        self._spawn(
            job_id,
            filename=filename,
            file_path=file_path,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_name=knowledge_base_name,
        )
        return await self.get_job(job_id) or {"id": job_id, "status": "queued"}

    async def list_jobs(
        self,
        limit: int = 30,
        *,
        owner_id: str | None = None,
        is_admin: bool = False,
    ) -> list[dict[str, Any]]:
        """List recent file ingestion jobs scoped to owner, hiding orphaned deleted-draft jobs."""
        async with self.db_manager.session() as session:
            stmt = select(IngestionJobModel)
            if owner_id is not None and not is_admin:
                stmt = stmt.where(IngestionJobModel.owner_id == owner_id)
            rows = (
                await session.execute(
                    stmt.order_by(desc(IngestionJobModel.created_at)).limit(limit)
                )
            ).scalars().all()
            draft_ids = list({row.draft_id for row in rows if row.draft_id})
            draft_status_map: dict[str, str] = {}
            if draft_ids:
                draft_rows = (
                    await session.execute(
                        select(IngestionDraftModel.id, IngestionDraftModel.status).where(
                            IngestionDraftModel.id.in_(draft_ids)
                        )
                    )
                ).all()
                draft_status_map = {str(did): str(st) for did, st in draft_rows}

            items: list[dict[str, Any]] = []
            for row in rows:
                if row.status == "succeeded" and row.draft_id:
                    draft_status = draft_status_map.get(row.draft_id)
                    if draft_status is None:
                        continue
                    item = self._serialize_job(row)
                    if draft_status == "published":
                        item["draft_id"] = None
                        item["stage"] = "已发布"
                    items.append(item)
                    continue
                items.append(self._serialize_job(row))
            return items

    async def delete_job(self, job_id: str) -> bool:
        """Delete a non-running ingestion job and discard its pending draft/staging tables."""
        file_path: str | None = None
        pending_draft_id: str | None = None
        async with self.db_manager.session() as session:
            job = await session.get(IngestionJobModel, job_id)
            if job is None:
                return False
            if job.status in {"queued", "running"}:
                raise ValueError("任务正在执行中，暂不可删除")
            file_path = job.file_path
            if job.draft_id:
                draft = await session.get(IngestionDraftModel, job.draft_id)
                if draft is not None and draft.status == "pending_review":
                    pending_draft_id = draft.id

        if pending_draft_id is not None:
            await discard_draft(self.db_manager, pending_draft_id)
            return True

        async with self.db_manager.session() as session:
            async with session.begin():
                job = await session.get(IngestionJobModel, job_id)
                if job is None:
                    return False
                await session.delete(job)

        if file_path:
            try:
                Path(file_path).unlink(missing_ok=True)
            except OSError:
                pass
        return True

    async def clear_jobs(
        self,
        *,
        owner_id: str | None = None,
        is_admin: bool = False,
    ) -> int:
        """Delete all non-running ingestion jobs scoped to owner (and their pending drafts)."""
        async with self.db_manager.session() as session:
            stmt = select(IngestionJobModel.id).where(
                IngestionJobModel.status.notin_(["queued", "running"])
            )
            if owner_id is not None and not is_admin:
                stmt = stmt.where(IngestionJobModel.owner_id == owner_id)
            job_ids = list((await session.execute(stmt)).scalars().all())

        deleted_count = 0
        for jid in job_ids:
            try:
                if await self.delete_job(str(jid)):
                    deleted_count += 1
            except ValueError:
                continue
        return deleted_count

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        """Fetch a single ingestion job status payload."""
        async with self.db_manager.session() as session:
            row = await session.get(IngestionJobModel, job_id)
            return self._serialize_job(row) if row else None

    def _serialize_job(self, row: IngestionJobModel) -> dict[str, Any]:
        return {
            "id": row.id,
            "source_kind": row.source_kind,
            "filename": row.filename,
            "knowledge_base_id": row.knowledge_base_id,
            "knowledge_base_name": row.knowledge_base_name,
            "owner_id": row.owner_id,
            "status": row.status,
            "stage": row.stage,
            "progress": row.progress,
            "draft_id": row.draft_id,
            "error_message": row.error_message,
            "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(),
        }

    def _spawn(
        self,
        job_id: str,
        *,
        filename: str,
        file_path: Path,
        knowledge_base_id: str | None = None,
        knowledge_base_name: str | None = None,
    ) -> None:
        task = asyncio.create_task(
            self._run_job(
                job_id,
                filename=filename,
                file_path=file_path,
                knowledge_base_id=knowledge_base_id,
                knowledge_base_name=knowledge_base_name,
            )
        )
        self._tasks[job_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(job_id, None))

    async def _update_job(self, job_id: str, **fields: Any) -> None:
        async with self.db_manager.session() as session:
            async with session.begin():
                await session.execute(
                    update(IngestionJobModel)
                    .where(IngestionJobModel.id == job_id)
                    .values(**fields)
                )

    async def _run_job(
        self,
        job_id: str,
        *,
        filename: str,
        file_path: Path,
        knowledge_base_id: str | None,
        knowledge_base_name: str | None,
    ) -> None:
        try:
            await self._update_job(job_id, status="running", stage="解析文件结构", progress=15)
            content = await asyncio.to_thread(file_path.read_bytes)
            sheets = await asyncio.to_thread(parse_uploaded_file, filename, content)

            await self._update_job(job_id, stage="统计字段画像", progress=35)
            profiles = []
            short_tag = job_id[:6]
            for idx, sheet in enumerate(sheets):
                slug = slugify_identifier(sheet.suggested_table_name, prefix=f"tbl{idx + 1}")
                physical_name = f"up_{slug[:32]}_{short_tag}"
                prof = profile_parsed_sheet(sheet, physical_name)
                prof.managed_upload = True
                profiles.append(prof)

            await self._update_job(job_id, stage="写入数仓暂存表", progress=60)
            staged_tables = await stage_sheets_to_dw(self.db_manager, sheets, profiles)

            await self._update_job(job_id, stage="LLM 语义与指标增强", progress=80)
            publish_mode = "create"
            target_kb_name = knowledge_base_name
            if knowledge_base_id:
                editor_payload = await get_knowledge_base_editor_payload(
                    self.db_manager, knowledge_base_id
                )
                if editor_payload is None:
                    raise ValueError("目标知识库不存在")
                if editor_payload["datasource_id"] != LOCAL_DATASOURCE_ID:
                    raise ValueError("外部数据库知识库不支持直接追加上传文件")
                publish_mode = "append"
                target_kb_name = editor_payload["knowledge_base_name"]
                existing_tables = [
                    TableProfile.model_validate(t) for t in editor_payload["tables"]
                ]
                new_names = {p.name for p in profiles}
                all_joins = recommend_joins([*existing_tables, *profiles])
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
                self.llm,
                source_name=filename,
                knowledge_base_id=knowledge_base_id,
                knowledge_base_name=target_kb_name,
                publish_mode=publish_mode,  # type: ignore[arg-type]
            )

            draft_id = job_id
            async with self.db_manager.session() as session:
                async with session.begin():
                    job_row = await session.get(IngestionJobModel, job_id)
                    job_owner_id = job_row.owner_id if job_row is not None else None
                    existing = await session.get(IngestionDraftModel, draft_id)
                    if existing is None:
                        session.add(
                            IngestionDraftModel(
                                id=draft_id,
                                source_kind="file_upload",
                                source_name=filename,
                                datasource_id=LOCAL_DATASOURCE_ID,
                                knowledge_base_id=review.knowledge_base_id,
                                knowledge_base_name=review.knowledge_base_name,
                                owner_id=job_owner_id,
                                status="pending_review",
                                draft_json=review.model_dump(),
                                staging_tables_json=staged_tables,
                            )
                        )
                    else:
                        existing.status = "pending_review"
                        existing.draft_json = review.model_dump()
                        existing.staging_tables_json = staged_tables

            await self._update_job(
                job_id,
                status="succeeded",
                stage="等待人工审核",
                progress=100,
                draft_id=draft_id,
            )
        except Exception as exc:
            logger.error("ingestion_job_failed", job_id=job_id, error=str(exc))
            await self._update_job(
                job_id,
                status="failed",
                stage="导入失败",
                error_message=str(exc)[:2000],
            )
