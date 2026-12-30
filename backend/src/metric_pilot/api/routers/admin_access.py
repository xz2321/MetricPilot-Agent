"""Administrator endpoints for departments, RLS/masking policies, and policy preview sandbox."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, select

from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.cache.query_cache import query_cache
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    DepartmentModel,
    KbAccessPolicyModel,
    KnowledgeBaseDepartmentModel,
    KnowledgeBaseModel,
    UserDepartmentModel,
    UserModel,
)
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.security.admin_audit import record_admin_audit
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.data_policy import (
    PolicyEnforcedQueryExecutor,
    apply_rls_to_sql,
    detect_sensitive_columns,
    load_user_kb_policies,
)
from metric_pilot.security.sql_guard import validate_and_rewrite_sql, validate_identifier

admin_access_router = APIRouter()

class CreateDepartmentRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)


class AssignDepartmentsRequest(BaseModel):
    department_ids: list[str] = Field(default_factory=list)


class CreateAccessPolicyRequest(BaseModel):
    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    target_type: Literal["all_users", "role", "department", "user"] = "all_users"
    target_id: str = Field(default="", max_length=64)
    policy_type: Literal["rls", "mask"] = "rls"
    table_name: str = Field(default="", max_length=128)
    column_name: str = Field(..., min_length=1, max_length=128)
    allowed_values: list[str] = Field(default_factory=list)
    mask_strategy: Literal["phone", "email", "id_card", "bank_card", "name", "redact", "hash"] = "redact"
    is_enabled: bool = True


class UpdateAccessPolicyRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    target_type: Literal["all_users", "role", "department", "user"] | None = None
    target_id: str | None = Field(default=None, max_length=64)
    table_name: str | None = Field(default=None, max_length=128)
    column_name: str | None = Field(default=None, min_length=1, max_length=128)
    allowed_values: list[str] | None = None
    mask_strategy: Literal["phone", "email", "id_card", "bank_card", "name", "redact", "hash"] | None = None
    is_enabled: bool | None = None


def _serialize_policy(row: KbAccessPolicyModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "knowledge_base_id": row.knowledge_base_id,
        "name": row.name,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "policy_type": row.policy_type,
        "table_name": row.table_name,
        "column_name": row.column_name,
        "allowed_values": list(row.allowed_values_json or []),
        "mask_strategy": row.mask_strategy,
        "is_enabled": bool(row.is_enabled),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


@admin_access_router.get("/departments")
async def list_departments(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> list[dict[str, Any]]:
    """List departments with member and linked knowledge base counts."""
    del admin
    async with db_manager.session() as session:
        depts = (
            await session.execute(select(DepartmentModel).order_by(DepartmentModel.created_at))
        ).scalars().all()
        member_counts = dict(
            (
                await session.execute(
                    select(UserDepartmentModel.department_id, func.count()).group_by(
                        UserDepartmentModel.department_id
                    )
                )
            ).all()
        )
        kb_counts = dict(
            (
                await session.execute(
                    select(KnowledgeBaseDepartmentModel.department_id, func.count()).group_by(
                        KnowledgeBaseDepartmentModel.department_id
                    )
                )
            ).all()
        )
    return [
        {
            "id": d.id,
            "name": d.name,
            "description": d.description,
            "member_count": int(member_counts.get(d.id, 0)),
            "kb_count": int(kb_counts.get(d.id, 0)),
            "created_at": d.created_at.isoformat() if d.created_at else "",
        }
        for d in depts
    ]


@admin_access_router.post("/departments", status_code=201)
async def create_department(
    body: CreateDepartmentRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Create a new enterprise department group."""
    clean_name = body.name.strip()
    async with db_manager.session() as session:
        existing = (
            await session.execute(
                select(DepartmentModel).where(DepartmentModel.name == clean_name)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="该部门名称已存在")
        dept = DepartmentModel(
            id=f"dept_{uuid.uuid4().hex[:10]}",
            name=clean_name,
            description=body.description.strip(),
        )
        session.add(dept)
        await record_admin_audit(
            session,
            actor=admin,
            action="department.create",
            target_type="department",
            target_id=dept.id,
            detail={"name": clean_name},
        )
        await session.commit()
        await session.refresh(dept)
    return {
        "id": dept.id,
        "name": dept.name,
        "description": dept.description,
        "member_count": 0,
        "kb_count": 0,
        "created_at": dept.created_at.isoformat() if dept.created_at else "",
    }


@admin_access_router.delete("/departments/{dept_id}")
async def delete_department(
    dept_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete a department and cascade its user/KB bindings."""
    async with db_manager.session() as session:
        async with session.begin():
            dept = await session.get(DepartmentModel, dept_id)
            if dept is None:
                raise HTTPException(status_code=404, detail="部门不存在")
            dept_name = dept.name
            await session.delete(dept)
            await record_admin_audit(
                session,
                actor=admin,
                action="department.delete",
                target_type="department",
                target_id=dept_id,
                detail={"name": dept_name},
            )
    return {"status": "ok"}


@admin_access_router.put("/users/{user_id}/departments")
async def set_user_departments(
    user_id: str,
    body: AssignDepartmentsRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Replace the department memberships assigned to a user."""
    unique_ids = list(dict.fromkeys(d.strip() for d in body.department_ids if d and d.strip()))
    async with db_manager.session() as session:
        async with session.begin():
            user = await session.get(UserModel, user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="用户不存在")
            await session.execute(
                delete(UserDepartmentModel).where(UserDepartmentModel.user_id == user_id)
            )
            for did in unique_ids:
                session.add(UserDepartmentModel(user_id=user_id, department_id=did))
            await record_admin_audit(
                session,
                actor=admin,
                action="user.set_departments",
                target_type="user",
                target_id=user_id,
                detail={"username": user.username, "department_ids": unique_ids},
            )
    return {"user_id": user_id, "department_ids": unique_ids}


@admin_access_router.get("/policies/suggest")
async def suggest_masking_policies(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    knowledge_base_id: str = Query(..., min_length=1, max_length=64),
) -> dict[str, Any]:
    """Scan a knowledge base catalog and suggest sensitive-column masking policies."""
    del admin
    async with db_manager.session() as session:
        catalog = await MetadataRepository(session).get_knowledge_base_catalog(knowledge_base_id)
        if catalog is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        rows = (
            await session.execute(
                select(KbAccessPolicyModel).where(
                    KbAccessPolicyModel.knowledge_base_id == knowledge_base_id,
                    KbAccessPolicyModel.policy_type == "mask",
                    KbAccessPolicyModel.is_enabled.is_(True),
                )
            )
        ).scalars().all()
    existing = [(r.table_name or "", r.column_name or "") for r in rows]
    suggestions = detect_sensitive_columns(catalog, existing)
    return {
        "knowledge_base_id": knowledge_base_id,
        "suggestions": suggestions,
    }


@admin_access_router.get("/policies")
async def list_access_policies(
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    knowledge_base_id: str | None = Query(default=None, max_length=64),
) -> list[dict[str, Any]]:
    """List RLS and sensitive-column masking policies."""
    del admin
    async with db_manager.session() as session:
        stmt = select(KbAccessPolicyModel).order_by(desc(KbAccessPolicyModel.created_at))
        if knowledge_base_id and knowledge_base_id.strip():
            stmt = stmt.where(KbAccessPolicyModel.knowledge_base_id == knowledge_base_id.strip())
        rows = (await session.execute(stmt)).scalars().all()
    return [_serialize_policy(r) for r in rows]


@admin_access_router.post("/policies", status_code=201)
async def create_access_policy(
    body: CreateAccessPolicyRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Create a validated RLS or column-masking policy on a knowledge base."""
    try:
        safe_col = validate_identifier(body.column_name.strip())
        safe_tbl = validate_identifier(body.table_name.strip()) if body.table_name.strip() else ""
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"表名或字段名非法：{exc}") from exc

    async with db_manager.session() as session:
        async with session.begin():
            kb = await session.get(KnowledgeBaseModel, body.knowledge_base_id)
            if kb is None:
                raise HTTPException(status_code=404, detail="关联的知识库不存在")
            row = KbAccessPolicyModel(
                id=f"pol_{uuid.uuid4().hex[:10]}",
                knowledge_base_id=body.knowledge_base_id,
                name=body.name.strip(),
                target_type=body.target_type,
                target_id=body.target_id.strip(),
                policy_type=body.policy_type,
                table_name=safe_tbl,
                column_name=safe_col,
                allowed_values_json=[v.strip() for v in body.allowed_values if v.strip()],
                mask_strategy=body.mask_strategy,
                is_enabled=body.is_enabled,
            )
            session.add(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="policy.create",
                target_type="policy",
                target_id=row.id,
                detail={
                    "knowledge_base_id": body.knowledge_base_id,
                    "policy_type": body.policy_type,
                    "table_name": safe_tbl,
                    "column_name": safe_col,
                },
            )
        await session.refresh(row)
    query_cache.invalidate_kb(body.knowledge_base_id)
    return _serialize_policy(row)


@admin_access_router.patch("/policies/{policy_id}")
async def update_access_policy(
    policy_id: str,
    body: UpdateAccessPolicyRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Update an existing RLS or masking policy."""
    try:
        safe_col = (
            validate_identifier(body.column_name.strip())
            if body.column_name is not None
            else None
        )
        safe_tbl = (
            validate_identifier(body.table_name.strip())
            if body.table_name is not None and body.table_name.strip()
            else ("" if body.table_name is not None else None)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"表名或字段名非法：{exc}") from exc

    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(KbAccessPolicyModel, policy_id)
            if row is None:
                raise HTTPException(status_code=404, detail="安全策略不存在")
            if body.name is not None:
                row.name = body.name.strip()
            if body.target_type is not None:
                row.target_type = body.target_type
            if body.target_id is not None:
                row.target_id = body.target_id.strip()
            if safe_tbl is not None:
                row.table_name = safe_tbl
            if safe_col is not None:
                row.column_name = safe_col
            if body.allowed_values is not None:
                row.allowed_values_json = [v.strip() for v in body.allowed_values if v.strip()]
            if body.mask_strategy is not None:
                row.mask_strategy = body.mask_strategy
            if body.is_enabled is not None:
                row.is_enabled = body.is_enabled
            await record_admin_audit(
                session,
                actor=admin,
                action="policy.toggle" if body.is_enabled is not None else "policy.update",
                target_type="policy",
                target_id=policy_id,
                detail={"knowledge_base_id": row.knowledge_base_id, "is_enabled": row.is_enabled},
            )
            kb_id = row.knowledge_base_id
        await session.refresh(row)
    query_cache.invalidate_kb(kb_id)
    return _serialize_policy(row)


@admin_access_router.delete("/policies/{policy_id}")
async def delete_access_policy(
    policy_id: str,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete an access security policy."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(KbAccessPolicyModel, policy_id)
            if row is None:
                raise HTTPException(status_code=404, detail="安全策略不存在")
            kb_id = row.knowledge_base_id
            pol_name = row.name
            await session.delete(row)
            await record_admin_audit(
                session,
                actor=admin,
                action="policy.delete",
                target_type="policy",
                target_id=policy_id,
                detail={"knowledge_base_id": kb_id, "name": pol_name},
            )
    query_cache.invalidate_kb(kb_id)
    return {"status": "ok"}


class PolicyPreviewRequest(BaseModel):
    """Admin sandbox request to simulate RLS rewriting and masking for a user."""

    user_id: str = Field(..., min_length=1, max_length=64)
    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=4000)
    execute_sample: bool = True



@admin_access_router.post("/policies/preview")
async def preview_access_policy(
    body: PolicyPreviewRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Simulate KB access, sqlglot RLS rewriting, and masked sample rows for a chosen user."""
    del admin
    async with db_manager.session() as session:
        user = await session.get(UserModel, body.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="目标用户不存在")
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="目标知识库不存在")
        try:
            dept_ids = list(
                (
                    await session.execute(
                        select(UserDepartmentModel.department_id).where(
                            UserDepartmentModel.user_id == user.id
                        )
                    )
                )
                .scalars()
                .all()
            )
        except Exception:
            dept_ids = []
        target_is_admin = user.role == "admin"
        has_access = can_access_kb(
            scope, user.id, target_is_admin, user_department_ids=dept_ids
        )
        rls_rules, mask_rules = await load_user_kb_policies(
            session,
            scope.id,
            user_id=user.id,
            is_admin=target_is_admin,
            user_department_ids=dept_ids,
        )

    dialect = (
        scope.dialect
        if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
        else "postgres"
    )
    try:
        validated = validate_and_rewrite_sql(
            body.sql,
            dialect=dialect,  # type: ignore[arg-type]
            allowed_tables=set(scope.allowed_tables),
            allowed_schema=scope.schema_name,
            max_rows=10,
        )
        rewritten_sql = apply_rls_to_sql(validated.sql, dialect=dialect, rules=rls_rules)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SQL 校验或改写失败：{exc}") from exc

    sample_columns: list[str] = []
    sample_rows: list[dict[str, Any]] = []
    execution_error: str | None = None
    if body.execute_sample and has_access:
        try:
            async with db_manager.session() as dw_session:
                executor: Any = PolicyEnforcedQueryExecutor(
                    resolve_query_executor(scope, dw_session, settings),
                    dialect=dialect,
                    rls_rules=rls_rules,
                    mask_rules=mask_rules,
                )
                exec_res = await executor.execute(
                    validated.sql, effective_limit=10, check_truncation=False
                )
                sample_columns = list(exec_res.get("columns") or [])
                sample_rows = list(exec_res.get("rows") or [])[:10]
        except Exception as exc:
            execution_error = str(exc)

    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name or user.username,
            "role": "admin" if target_is_admin else "user",
            "department_ids": dept_ids,
        },
        "knowledge_base_id": scope.id,
        "can_access_kb": has_access,
        "rls_rules": [
            {
                "table_name": r.table_name,
                "column_name": r.column_name,
                "allowed_values": list(r.allowed_values),
            }
            for r in rls_rules
        ],
        "mask_rules": [
            {
                "table_name": m.table_name,
                "column_name": m.column_name,
                "strategy": m.strategy,
            }
            for m in mask_rules
        ],
        "original_sql": body.sql,
        "validated_sql": validated.sql,
        "rewritten_sql": rewritten_sql,
        "sample_columns": sample_columns,
        "sample_rows": sample_rows,
        "execution_error": execution_error,
    }


