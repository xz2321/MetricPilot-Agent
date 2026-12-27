"""Repositories for knowledge base metadata, sessions, and read-only SQL execution."""

import re
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, desc, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from metric_pilot.db.models import (
    CheckpointModel,
    CheckpointWriteModel,
    ColumnMetaModel,
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    MessageModel,
    MetricMetaModel,
    QueryFeedbackModel,
    SessionModel,
    TableMetaModel,
    UserModel,
)
from metric_pilot.security.sql_guard import build_safe_probe_sql, validate_identifier


@dataclass(frozen=True)
class KnowledgeBaseScope:
    """Resolved execution scope for a knowledge base."""

    id: str
    name: str
    description: str
    dialect: str
    schema_name: str
    allowed_tables: set[str]
    datasource_id: str = "local_retail_dw"
    datasource_kind: str = "local_dw"
    connection_uri_encrypted: str | None = None
    owner_id: str | None = None
    visibility: str = "private"
    department_ids: frozenset[str] = frozenset()


def can_access_kb(
    scope: KnowledgeBaseScope,
    user_id: str | None,
    is_admin: bool = False,
    user_department_ids: list[str] | set[str] | frozenset[str] | None = None,
) -> bool:
    """Return True when the user can read/query the given knowledge base."""
    if is_admin or scope.visibility == "public":
        return True
    if user_id and scope.owner_id == user_id:
        return True
    if scope.visibility == "team" and user_department_ids:
        return bool(scope.department_ids & set(user_department_ids))
    return False


def can_manage_kb(
    scope: KnowledgeBaseScope,
    user_id: str | None,
    is_admin: bool = False,
) -> bool:
    """Return True when the user can edit, rename, append to, or delete the KB."""
    if is_admin:
        return True
    return bool(user_id and scope.owner_id == user_id)


def _serialize_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


class MetadataRepository:
    """Read/write queries against app-schema metadata and session tables."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_knowledge_bases(
        self,
        *,
        user_id: str | None = None,
        is_admin: bool = False,
        public_only: bool = False,
        user_department_ids: list[str] | set[str] | frozenset[str] | None = None,
    ) -> list[dict[str, Any]]:
        """List visible knowledge bases along with table counts, dialect, and ownership."""
        stmt = select(KnowledgeBaseModel).order_by(KnowledgeBaseModel.created_at)
        dept_set = set(user_department_ids or ())
        if public_only:
            stmt = stmt.where(KnowledgeBaseModel.visibility == "public")
        kbs = (await self.session.execute(stmt)).scalars().all()
        kb_dept_map: dict[str, list[str]] = {}
        try:
            kd_rows = (await self.session.execute(select(KnowledgeBaseDepartmentModel))).scalars().all()
            for kd in kd_rows:
                kb_dept_map.setdefault(kd.knowledge_base_id, []).append(kd.department_id)
        except Exception:
            kb_dept_map = {}

        if not public_only and user_id is not None and not is_admin:
            kbs = [
                kb
                for kb in kbs
                if getattr(kb, "visibility", "private") == "public"
                or getattr(kb, "owner_id", None) == user_id
                or (
                    getattr(kb, "visibility", "private") == "team"
                    and bool(dept_set & set(kb_dept_map.get(kb.id, [])))
                )
            ]

        tables = (await self.session.execute(select(TableMetaModel))).scalars().all()
        tables_by_kb: dict[str, list[TableMetaModel]] = {}
        for table in tables:
            tables_by_kb.setdefault(table.knowledge_base_id, []).append(table)

        owner_ids = list({kb.owner_id for kb in kbs if kb.owner_id})
        owner_names: dict[str, str] = {}
        if owner_ids:
            owner_rows = (
                await self.session.execute(
                    select(UserModel).where(UserModel.id.in_(owner_ids))
                )
            ).scalars().all()
            owner_names = {u.id: (u.display_name or u.username) for u in owner_rows}

        items: list[dict[str, Any]] = []
        for kb in kbs:
            kb_tables = tables_by_kb.get(kb.id, [])
            raw_vis = getattr(kb, "visibility", "private")
            vis = raw_vis if raw_vis in {"public", "team", "private"} else "private"
            owner_id = getattr(kb, "owner_id", None)
            can_edit = bool(is_admin or (user_id and owner_id == user_id))
            items.append(
                {
                    "id": kb.id,
                    "name": kb.name,
                    "description": kb.description,
                    "dialect": kb.datasource.dialect,
                    "table_count": len(kb_tables),
                    "tables": [t.name for t in kb_tables],
                    "datasource_id": kb.datasource_id,
                    "datasource_kind": kb.datasource.kind,
                    "owner_id": owner_id,
                    "owner_name": owner_names.get(owner_id or "", ""),
                    "visibility": vis,
                    "department_ids": kb_dept_map.get(kb.id, []),
                    "can_edit": can_edit,
                }
            )
        return items

    async def get_knowledge_base_scope(self, kb_id: str) -> KnowledgeBaseScope | None:
        """Resolve dialect, schema, allowed tables, and team departments for a KB."""
        kb = (
            await self.session.execute(
                select(KnowledgeBaseModel).where(KnowledgeBaseModel.id == kb_id)
            )
        ).scalar_one_or_none()
        if kb is None:
            return None

        table_names = (
            await self.session.execute(
                select(TableMetaModel.name).where(TableMetaModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()

        dept_ids: frozenset[str] = frozenset()
        try:
            kd_ids = (
                await self.session.execute(
                    select(KnowledgeBaseDepartmentModel.department_id).where(
                        KnowledgeBaseDepartmentModel.knowledge_base_id == kb_id
                    )
                )
            ).scalars().all()
            dept_ids = frozenset(kd_ids)
        except Exception:
            dept_ids = frozenset()

        raw_vis = getattr(kb, "visibility", "private")
        vis = raw_vis if raw_vis in {"public", "team", "private"} else "private"
        return KnowledgeBaseScope(
            id=kb.id,
            name=kb.name,
            description=kb.description,
            dialect=kb.datasource.dialect,
            schema_name=kb.datasource.schema_name,
            allowed_tables=set(table_names),
            datasource_id=kb.datasource_id,
            datasource_kind=kb.datasource.kind,
            connection_uri_encrypted=kb.datasource.connection_uri_encrypted,
            owner_id=getattr(kb, "owner_id", None),
            visibility=vis,
            department_ids=dept_ids,
        )

    async def knowledge_base_name_exists(
        self, name: str, *, excluding_id: str | None = None
    ) -> bool:
        """Check whether a knowledge base name already exists."""
        stmt = select(KnowledgeBaseModel.id).where(KnowledgeBaseModel.name == name)
        if excluding_id is not None:
            stmt = stmt.where(KnowledgeBaseModel.id != excluding_id)
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def rename_knowledge_base(self, kb_id: str, new_name: str) -> bool:
        """Rename an existing knowledge base inside a transaction."""
        kb = (
            await self.session.execute(
                select(KnowledgeBaseModel).where(KnowledgeBaseModel.id == kb_id)
            )
        ).scalar_one_or_none()
        if kb is None:
            return False
        kb.name = new_name
        await self.session.commit()
        return True

    async def get_knowledge_base_catalog(self, kb_id: str) -> dict[str, Any] | None:
        """Return compact table and metric summary for a knowledge base."""
        scope = await self.get_knowledge_base_scope(kb_id)
        if scope is None:
            return None

        tables = (
            await self.session.execute(
                select(TableMetaModel)
                .where(TableMetaModel.knowledge_base_id == kb_id)
                .order_by(TableMetaModel.name)
            )
        ).scalars().all()
        metrics = (
            await self.session.execute(
                select(MetricMetaModel)
                .where(MetricMetaModel.knowledge_base_id == kb_id)
                .order_by(MetricMetaModel.name)
            )
        ).scalars().all()
        columns = (
            await self.session.execute(
                select(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id)
            )
        ).scalars().all()

        cjk_re = re.compile(r"[\u4e00-\u9fff]")
        desc_split_re = re.compile(r"[，。；：,.;:(（]")
        column_labels: dict[str, str] = {}
        for col in columns:
            key = col.name.lower()
            if key in column_labels:
                continue
            label: str | None = None
            for alias in col.aliases or []:
                s = str(alias or "").strip()
                if s and len(s) <= 16 and cjk_re.search(s):
                    label = s
                    break
            if label is None and col.description:
                head = desc_split_re.split(col.description.strip(), 1)[0].strip()
                if head and len(head) <= 18 and cjk_re.search(head):
                    label = head
            if label:
                column_labels[key] = label

        for m in metrics:
            m_name = str(m.name or "").strip()
            if m_name and cjk_re.search(m_name):
                for alias in m.aliases or []:
                    a = str(alias or "").strip().lower()
                    if a and not cjk_re.search(a) and a not in column_labels:
                        column_labels[a] = m_name

        cols_by_table: dict[str, list[dict[str, Any]]] = {}
        for col in sorted(columns, key=lambda c: c.name):
            cols_by_table.setdefault(col.table_id, []).append(
                {
                    "id": col.id,
                    "name": col.name,
                    "data_type": col.data_type,
                    "role": col.role,
                    "description": col.description,
                    "aliases": list(col.aliases or []),
                    "enum_values": [
                        str(v) for v in (getattr(col, "sample_values", None) or [])[:12]
                    ],
                }
            )

        return {
            "id": scope.id,
            "name": scope.name,
            "description": scope.description,
            "dialect": scope.dialect,
            "column_labels": column_labels,
            "tables": [
                {
                    "id": t.id,
                    "name": t.name,
                    "role": t.role,
                    "description": t.description,
                    "row_count": t.row_count,
                    "time_column": t.time_column,
                    "min_date": t.min_date,
                    "max_date": t.max_date,
                    "columns": cols_by_table.get(t.id, []),
                }
                for t in tables
            ],
            "metrics": [
                {
                    "id": m.id,
                    "name": m.name,
                    "aliases": m.aliases,
                    "description": m.description,
                    "formula_sql": m.formula_sql,
                    "dependent_columns": list(m.dependent_columns or []),
                    "is_default": m.is_default,
                }
                for m in metrics
            ],
        }

    async def ensure_session(
        self,
        session_id: str | None,
        knowledge_base_id: str | None,
        title: str,
        *,
        owner_id: str | None = None,
    ) -> str:
        """Create a new session if absent or update its timestamp, enforcing ownership."""
        sid = session_id or uuid.uuid4().hex
        existing = (
            await self.session.execute(select(SessionModel).where(SessionModel.id == sid))
        ).scalar_one_or_none()
        if existing is None:
            self.session.add(
                SessionModel(
                    id=sid,
                    title=title[:80] or "新会话",
                    knowledge_base_id=knowledge_base_id,
                    owner_id=owner_id,
                )
            )
        else:
            existing_owner = getattr(existing, "owner_id", None)
            if owner_id is not None and existing_owner not in (None, owner_id):
                raise PermissionError("无权访问他人的会话")
            if existing_owner is None and owner_id is not None:
                existing.owner_id = owner_id
            if knowledge_base_id:
                existing.knowledge_base_id = knowledge_base_id
        await self.session.commit()
        return sid

    async def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        payload: dict[str, Any] | None = None,
    ) -> str:
        """Append a message record to a persisted session."""
        msg_id = uuid.uuid4().hex
        self.session.add(
            MessageModel(
                id=msg_id,
                session_id=session_id,
                role=role,
                content=content,
                payload_json=payload or {},
            )
        )
        await self.session.commit()
        return msg_id

    async def list_sessions(
        self, limit: int = 50, *, owner_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List recent sessions ordered by latest update, scoped to owner when provided."""
        stmt = select(SessionModel).order_by(desc(SessionModel.updated_at)).limit(limit)
        if owner_id is not None:
            stmt = stmt.where(SessionModel.owner_id == owner_id)
        rows = (await self.session.execute(stmt)).scalars().all()
        return [
            {
                "id": row.id,
                "title": row.title,
                "knowledge_base_id": row.knowledge_base_id,
                "created_at": row.created_at.isoformat(),
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
        ]

    async def get_session_messages(
        self, session_id: str, *, owner_id: str | None = None
    ) -> dict[str, Any] | None:
        """Fetch session metadata and ordered message turns, enforcing ownership."""
        stmt = select(SessionModel).where(SessionModel.id == session_id)
        if owner_id is not None:
            stmt = stmt.where(SessionModel.owner_id == owner_id)
        session_row = (await self.session.execute(stmt)).scalar_one_or_none()
        if session_row is None:
            return None

        messages = (
            await self.session.execute(
                select(MessageModel)
                .where(MessageModel.session_id == session_id)
                .order_by(MessageModel.created_at)
            )
        ).scalars().all()
        feedback_by_msg: dict[str, dict[str, Any]] = {}
        msg_ids = [msg.id for msg in messages if msg.role == "assistant"]
        if owner_id and msg_ids:
            try:
                fb_rows = (
                    await self.session.execute(
                        select(QueryFeedbackModel)
                        .where(
                            QueryFeedbackModel.user_id == owner_id,
                            QueryFeedbackModel.message_id.in_(msg_ids),
                        )
                        .order_by(desc(QueryFeedbackModel.created_at))
                    )
                ).scalars().all()
                for fb in fb_rows:
                    if fb.message_id and fb.message_id not in feedback_by_msg:
                        feedback_by_msg[fb.message_id] = {
                            "id": fb.id,
                            "rating": fb.rating,
                            "status": fb.status,
                            "correction_note": fb.correction_note or "",
                            "expected_sql": fb.expected_sql or "",
                        }
            except Exception:
                feedback_by_msg = {}
        return {
            "id": session_row.id,
            "title": session_row.title,
            "knowledge_base_id": session_row.knowledge_base_id,
            "created_at": session_row.created_at.isoformat(),
            "updated_at": session_row.updated_at.isoformat(),
            "messages": [
                {
                    "id": msg.id,
                    "role": msg.role,
                    "content": msg.content,
                    "payload": msg.payload_json,
                    "feedback": feedback_by_msg.get(msg.id),
                    "created_at": msg.created_at.isoformat(),
                }
                for msg in messages
            ],
        }

    async def get_recent_messages(
        self, session_id: str, limit: int = 8
    ) -> list[dict[str, str]]:
        """Return the latest message turns in chronological order for multi-turn context."""
        rows = (
            await self.session.execute(
                select(MessageModel)
                .where(MessageModel.session_id == session_id)
                .order_by(desc(MessageModel.created_at))
                .limit(limit)
            )
        ).scalars().all()
        return [{"role": row.role, "content": row.content} for row in reversed(rows)]

    async def delete_session(self, session_id: str, *, owner_id: str | None = None) -> bool:
        """Delete a conversation session along with its messages and LangGraph checkpoints."""
        stmt = select(SessionModel).where(SessionModel.id == session_id)
        if owner_id is not None:
            stmt = stmt.where(SessionModel.owner_id == owner_id)
        session_row = (await self.session.execute(stmt)).scalar_one_or_none()
        if session_row is None:
            return False

        await self.session.execute(
            delete(CheckpointWriteModel).where(CheckpointWriteModel.thread_id == session_id)
        )
        await self.session.execute(
            delete(CheckpointModel).where(CheckpointModel.thread_id == session_id)
        )
        await self.session.execute(
            delete(MessageModel).where(MessageModel.session_id == session_id)
        )
        await self.session.delete(session_row)
        await self.session.commit()
        return True

    async def rename_session(
        self, session_id: str, new_title: str, *, owner_id: str | None = None
    ) -> bool:
        """Rename a conversation session owned by owner_id."""
        stmt = select(SessionModel).where(SessionModel.id == session_id)
        if owner_id is not None:
            stmt = stmt.where(SessionModel.owner_id == owner_id)
        session_row = (await self.session.execute(stmt)).scalar_one_or_none()
        if session_row is None:
            return False
        session_row.title = new_title.strip()[:120]
        await self.session.commit()
        return True

    async def delete_sessions_bulk(
        self,
        *,
        owner_id: str,
        session_ids: list[str] | None = None,
    ) -> int:
        """Delete multiple or all sessions owned by owner_id along with messages/checkpoints."""
        stmt = select(SessionModel.id).where(SessionModel.owner_id == owner_id)
        if session_ids is not None:
            cleaned = [sid.strip() for sid in session_ids if sid and sid.strip()]
            if not cleaned:
                return 0
            stmt = stmt.where(SessionModel.id.in_(cleaned))
        target_ids = list((await self.session.execute(stmt)).scalars().all())
        if not target_ids:
            return 0
        await self.session.execute(
            delete(CheckpointWriteModel).where(CheckpointWriteModel.thread_id.in_(target_ids))
        )
        await self.session.execute(
            delete(CheckpointModel).where(CheckpointModel.thread_id.in_(target_ids))
        )
        await self.session.execute(
            delete(MessageModel).where(MessageModel.session_id.in_(target_ids))
        )
        await self.session.execute(
            delete(SessionModel).where(SessionModel.id.in_(target_ids))
        )
        await self.session.commit()
        return len(target_ids)


class QueryExecutor:
    """Execute validated analytical SQL inside a read-only PostgreSQL transaction."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        schema_name: str = "dw",
        timeout_ms: int = 15000,
    ) -> None:
        self.session = session
        self.schema_name = validate_identifier(schema_name)
        self.timeout_ms = int(timeout_ms)

    async def _prepare_readonly_tx(self, *, timeout_ms: int | None = None) -> None:
        effective_timeout = int(timeout_ms if timeout_ms is not None else self.timeout_ms)
        await self.session.execute(text(f"SET LOCAL search_path TO {self.schema_name}"))
        await self.session.execute(text("SET LOCAL TRANSACTION READ ONLY"))
        await self.session.execute(text(f"SET LOCAL statement_timeout = {effective_timeout}"))

    async def probe_similar_values(
        self,
        table_name: str,
        column_name: str,
        patterns: list[str],
        *,
        row_count: int = 0,
        limit: int = 8,
        probe_timeout_ms: int = 1500,
    ) -> list[str]:
        """Probe distinct matching values on an unindexed text column with sampling & tight timeout."""
        clean_patterns = [p for p in patterns if p][:6]
        if not clean_patterns:
            return []
        sql = build_safe_probe_sql(
            table_name,
            column_name,
            dialect="postgres",
            row_count=row_count,
            pattern_count=len(clean_patterns),
            limit=limit,
        )
        params = {f"p{i}": pat for i, pat in enumerate(clean_patterns)}
        effective_timeout = min(self.timeout_ms, max(100, int(probe_timeout_ms)))
        try:
            async with self.session.begin():
                await self._prepare_readonly_tx(timeout_ms=effective_timeout)
                rows = (await self.session.execute(text(sql), params)).scalars().all()
            return [str(v).strip() for v in rows if v is not None and str(v).strip()]
        except Exception:
            return []

    async def explain(self, sql: str) -> None:
        """Run EXPLAIN on the validated SQL inside a read-only transaction."""
        async with self.session.begin():
            await self._prepare_readonly_tx()
            await self.session.execute(text(f"EXPLAIN {sql}"))

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        """Execute validated SQL and serialize rows with truncation detection."""
        started = time.perf_counter()
        ok = False
        try:
            async with self.session.begin():
                await self._prepare_readonly_tx()
                result = await self.session.execute(text(sql))
                columns = list(result.keys())
                fetch_limit = effective_limit + 1 if check_truncation else effective_limit
                raw_rows = result.mappings().fetchmany(fetch_limit)
            ok = True
        finally:
            try:
                from metric_pilot.config.settings import get_settings
                from metric_pilot.observability.metrics import metrics_registry

                metrics_registry.record_sql_execution(
                    dialect="postgres",
                    duration_sec=time.perf_counter() - started,
                    ok=ok,
                    slow_threshold_ms=get_settings().slow_sql_threshold_ms,
                )
            except Exception:
                pass

        has_more = check_truncation and len(raw_rows) > effective_limit
        trimmed = raw_rows[:effective_limit]
        serialized_rows = [
            {key: _serialize_value(val) for key, val in dict(row).items()}
            for row in trimmed
        ]
        return {
            "columns": columns,
            "rows": serialized_rows,
            "row_count": len(serialized_rows),
            "truncated": has_more,
            "row_limit": effective_limit,
        }
