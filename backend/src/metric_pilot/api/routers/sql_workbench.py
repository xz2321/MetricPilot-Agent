"""SQL Workbench endpoints: custom read-only SQL execution, EXPLAIN diagnostics, and AI copilot."""

import json
import sys
import time
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from metric_pilot.agents.analysis_agent import run_analysis_and_viz
from metric_pilot.agents.report_agent import _extract_kpi_items
from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object
from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_fast_llm,
)
from metric_pilot.config.errors import (
    ExternalDbFriendlyError,
    format_external_db_error,
    is_external_db_connection_error,
)
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import SavedReportModel
from metric_pilot.db.repositories import MetadataRepository, can_access_kb
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.data_policy import (
    PolicyEnforcedQueryExecutor,
    load_user_kb_policies,
)
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

sql_workbench_router = APIRouter()


def _dep(name: str, fallback: Any) -> Any:
    """Resolve dependency via reports module so existing test patches on reports.* keep working."""
    mod = sys.modules.get("metric_pilot.api.routers.reports")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback


class RunCustomSqlRequest(BaseModel):
    """Inline analyst SQL tweak request with mandatory read-only guardrails & RLS."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=20000)
    title: str = Field(default="自定义 SQL 查询", max_length=200)
    kind: str = Field(default="chart", max_length=32)
    saved_report_id: str | None = Field(default=None, max_length=64)
    section_id: str | None = Field(default=None, max_length=64)


class ExplainSqlRequest(BaseModel):
    """Request payload for read-only SQL EXPLAIN plan inspection."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=20000)


class AssistSqlRequest(BaseModel):
    """Request payload for AI SQL explanation or optimization."""

    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    sql: str = Field(..., min_length=1, max_length=20000)
    action: Literal["explain", "optimize"] = "explain"


def parse_explain_diagnostics(dialect: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract seq-scan warnings, estimated rows/cost, and readable plan lines from EXPLAIN."""
    plan_lines: list[str] = []
    has_seq_scan = False
    estimated_rows: int | None = None
    estimated_cost: float | None = None
    warnings: list[str] = []

    if dialect == "postgres" and rows:
        first_val = next(iter(rows[0].values()), None)
        parsed_json: Any = None
        if isinstance(first_val, (list, dict)):
            parsed_json = first_val
        elif isinstance(first_val, str) and first_val.strip().startswith(("[", "{")):
            try:
                parsed_json = json.loads(first_val)
            except Exception:
                parsed_json = None

        if isinstance(parsed_json, list) and parsed_json and isinstance(parsed_json[0], dict):
            root_plan = parsed_json[0].get("Plan")
            if isinstance(root_plan, dict):
                estimated_rows = int(root_plan.get("Plan Rows") or 0)
                estimated_cost = round(float(root_plan.get("Total Cost") or 0.0), 2)

                def _walk(node: dict[str, Any], depth: int = 0) -> None:
                    nonlocal has_seq_scan
                    ntype = str(node.get("Node Type") or "")
                    rel = str(node.get("Relation Name") or "")
                    rows_est = node.get("Plan Rows")
                    cost_est = node.get("Total Cost")
                    indent = "  " * depth
                    label = f"{indent}{ntype}"
                    if rel:
                        label += f" on {rel}"
                    if rows_est is not None or cost_est is not None:
                        label += f" (rows={rows_est}, cost={cost_est})"
                    plan_lines.append(label)
                    if "Seq Scan" in ntype:
                        has_seq_scan = True
                        if rel and int(rows_est or 0) >= 1000:
                            warnings.append(
                                f"表 {rel} 触发全表扫描（Seq Scan，预估 {rows_est} 行），建议添加时间或索引列过滤条件。"
                            )
                    for child in node.get("Plans") or []:
                        if isinstance(child, dict):
                            _walk(child, depth + 1)

                _walk(root_plan)
        else:
            for r in rows:
                line = " | ".join(str(v) for v in r.values() if v is not None)
                plan_lines.append(line)
                if "Seq Scan" in line:
                    has_seq_scan = True
    else:
        for r in rows:
            line = " | ".join(f"{k}: {v}" for k, v in r.items() if v is not None)
            plan_lines.append(line)
            if str(r.get("type") or "").upper() == "ALL" or "FULL" in line.upper():
                has_seq_scan = True
            if estimated_rows is None and isinstance(r.get("rows"), (int, float)):
                estimated_rows = int(r["rows"])

    if has_seq_scan and not warnings:
        warnings.append("检测到全表扫描（Seq Scan / ALL），大表查询建议补充索引过滤或聚合条件。")
    if estimated_rows is not None and estimated_rows >= 50000:
        warnings.append(f"预估扫描/输出行数较高（约 {estimated_rows:,} 行），建议增加 LIMIT 或时间窗口。")
    if not warnings:
        warnings.append("执行计划健康，未发现明显性能风险。")

    return {
        "has_seq_scan": has_seq_scan,
        "estimated_rows": estimated_rows,
        "estimated_cost": estimated_cost,
        "warnings": warnings,
        "plan_lines": plan_lines[:60],
    }


def _unescape_llm_text(text: str) -> str:
    """Convert double-escaped literal newlines/tabs from LLM JSON strings into real whitespace."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n")
    cleaned = cleaned.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "  ")
    return cleaned.strip()


@sql_workbench_router.post("/explain-sql")
async def explain_custom_sql(
    body: ExplainSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Run read-only EXPLAIN diagnostics for a validated SQL query in SQL Workbench."""
    if not current_user.has_scope("query"):
        raise HTTPException(status_code=403, detail="当前 API Key 缺少 query 权限范围")
    started = time.perf_counter()
    repo_cls = _dep("MetadataRepository", MetadataRepository)
    load_policies = _dep("load_user_kb_policies", load_user_kb_policies)
    async with db_manager.session() as session:
        repo = repo_cls(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        rls_rules, mask_rules = await load_policies(
            session,
            body.knowledge_base_id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )

    dialect: str = (
        scope.dialect
        if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
        else "postgres"
    )
    if dialect == "mssql":
        raise HTTPException(status_code=400, detail="当前 SQL Server 连接器暂不支持 EXPLAIN 体检")

    try:
        validated = validate_and_rewrite_sql(
            body.sql,
            dialect=dialect,  # type: ignore[arg-type]
            allowed_tables=set(scope.allowed_tables),
            allowed_schema=scope.schema_name,
            max_rows=settings.sql_max_rows,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SQL 安全校验未通过：{exc}") from exc

    sql_to_explain = validated.sql
    if rls_rules:
        policy_exec = PolicyEnforcedQueryExecutor(
            None,  # type: ignore[arg-type]
            dialect=dialect,
            rls_rules=rls_rules,
            mask_rules=mask_rules,
        )
        try:
            sql_to_explain = policy_exec.rewrite_sql(sql_to_explain)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"行级权限策略重写失败：{exc}") from exc

    explain_sql = (
        f"EXPLAIN (FORMAT JSON) {sql_to_explain}"
        if dialect == "postgres"
        else f"EXPLAIN {sql_to_explain}"
    )

    try:
        async with db_manager.session() as dw_session:
            executor: Any = resolve_query_executor(scope, dw_session, settings)
            exec_res = await executor.execute(explain_sql, effective_limit=100, check_truncation=False)
    except ExternalDbFriendlyError as exc:
        raise HTTPException(status_code=400, detail=exc.user_message) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"EXPLAIN 执行失败：{exc}") from exc

    diag = parse_explain_diagnostics(dialect, list(exec_res.get("rows") or []))
    return {
        "sql": validated.sql,
        "dialect": dialect,
        "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
        **diag,
    }


@sql_workbench_router.post("/assist-sql")
async def assist_custom_sql(
    body: AssistSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    fast_llm: Annotated[BaseChatModel, Depends(get_fast_llm)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Use fast LLM to explain or optimize a read-only SQL query inside SQL Workbench."""
    if not current_user.has_scope("query"):
        raise HTTPException(status_code=403, detail="当前 API Key 缺少 query 权限范围")
    repo_cls = _dep("MetadataRepository", MetadataRepository)
    async with db_manager.session() as session:
        repo = repo_cls(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        catalog = await repo.get_knowledge_base_catalog(body.knowledge_base_id)

    tables_brief = [
        f"{t['name']}({', '.join(c['name'] for c in (t.get('columns') or [])[:12])})"
        for t in (catalog or {}).get("tables", [])[:10]
    ]
    action_label = (
        "逐段用通俗中文解释查询逻辑与指标口径"
        if body.action == "explain"
        else "检查性能隐患、边界风险（如除零、NULL、笛卡尔积、缺 LIMIT）并给出优化后 SQL"
    )
    sys_prompt = (
        "你是 MetricPilot 的资深 SQL 分析师副驾驶。"
        "请严格输出 JSON 对象："
        '{"explanation": "中文解释", "tips": ["建议1", "建议2"], "suggested_sql": "仅优化模式给出只读 SELECT/WITH SQL，否则为空字符串"}。'
    )
    user_prompt = (
        f"任务：{action_label}\n"
        f"方言：{scope.dialect}\n"
        f"相关表结构：{'; '.join(tables_brief)}\n"
        f"待处理 SQL：\n{body.sql.strip()}"
    )
    try:
        resp = await fast_llm.ainvoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=user_prompt)]
        )
        raw_text = _extract_text(resp)
        try:
            parsed = _parse_json_object(raw_text) or {}
        except Exception:
            parsed = {}
        tips = parsed.get("tips") if isinstance(parsed.get("tips"), list) else []
        suggested = _unescape_llm_text(str(parsed.get("suggested_sql") or ""))
        explanation = _unescape_llm_text(str(parsed.get("explanation") or raw_text))
        return {
            "action": body.action,
            "explanation": explanation or "已完成 SQL 分析。",
            "tips": [_unescape_llm_text(str(t)) for t in tips if str(t).strip()][:6],
            "suggested_sql": suggested if body.action == "optimize" else "",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI SQL 副驾驶调用失败：{exc}") from exc


@sql_workbench_router.post("/run-sql")
async def run_custom_sql(
    body: RunCustomSqlRequest,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Execute an analyst-tweaked read-only SQL query with AST guardrails, RLS, and masking."""
    if not current_user.has_scope("query"):
        raise HTTPException(status_code=403, detail="当前 API Key 缺少 query 权限范围")
    started = time.perf_counter()
    repo_cls = _dep("MetadataRepository", MetadataRepository)
    load_policies = _dep("load_user_kb_policies", load_user_kb_policies)
    async with db_manager.session() as session:
        repo = repo_cls(session)
        scope = await repo.get_knowledge_base_scope(body.knowledge_base_id)
        if scope is None:
            raise HTTPException(status_code=404, detail="关联的知识库不存在")
        if not can_access_kb(
            scope,
            current_user.id,
            current_user.is_admin,
            user_department_ids=current_user.department_ids,
        ):
            raise HTTPException(status_code=403, detail="无权访问该私有知识库")
        rls_rules, mask_rules = await load_policies(
            session,
            body.knowledge_base_id,
            user_id=current_user.id,
            is_admin=current_user.is_admin,
            user_department_ids=current_user.department_ids,
        )

    dialect: str = (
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
            max_rows=settings.sql_max_rows,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SQL 安全校验未通过：{exc}") from exc

    try:
        async with db_manager.session() as dw_session:
            executor: Any = resolve_query_executor(scope, dw_session, settings)
            if rls_rules or mask_rules:
                executor = PolicyEnforcedQueryExecutor(
                    executor,
                    dialect=dialect,
                    rls_rules=rls_rules,
                    mask_rules=mask_rules,
                )
            exec_res = await executor.execute(
                validated.sql,
                effective_limit=validated.effective_limit,
                check_truncation=validated.check_truncation,
            )
    except ExternalDbFriendlyError as exc:
        raise HTTPException(status_code=400, detail=exc.user_message) from exc
    except Exception as exc:
        if is_external_db_connection_error(exc):
            raise HTTPException(
                status_code=400,
                detail=format_external_db_error(exc, dialect=dialect, operation="执行自定义 SQL"),
            ) from exc
        raise HTTPException(status_code=400, detail=f"SQL 执行失败：{exc}") from exc

    cols = list(exec_res.get("columns") or [])
    rows = list(exec_res.get("rows") or [])
    row_count = int(exec_res.get("row_count", len(rows)))
    truncated = bool(exec_res.get("truncated", False))
    kpis: list[dict[str, Any]] = []
    chart_payload: dict[str, Any] | None = None
    card_title = body.title.strip() or "自定义 SQL 查询"

    if body.kind == "kpi":
        kpis = _extract_kpi_items(cols, rows)
    elif rows:
        viz = run_analysis_and_viz(
            card_title,
            [{**exec_res, "sub_query": card_title}],
            stream_writer=None,
        )
        chart_spec = viz.get("chart_spec") or {}
        if chart_spec.get("chart_type") and chart_spec.get("chart_type") != "table_only":
            chart_payload = {
                "chart_type": chart_spec["chart_type"],
                "title": card_title,
                "option": chart_spec.get("echarts_option") or {},
                **({"note": chart_spec["note"]} if chart_spec.get("note") else {}),
            }

    persisted = False
    if body.saved_report_id and body.section_id:
        async with db_manager.session() as session:
            async with session.begin():
                report_row = await session.get(SavedReportModel, body.saved_report_id)
                if report_row is not None and (
                    report_row.owner_id == current_user.id or current_user.is_admin
                ):
                    payload = dict(report_row.report_json or {})
                    new_secs: list[dict[str, Any]] = []
                    updated_flag = False
                    for sec in payload.get("sections") or []:
                        s_copy = dict(sec)
                        if s_copy.get("id") == body.section_id:
                            s_copy["status"] = "done"
                            s_copy.pop("error", None)
                            s_copy["sql"] = validated.sql
                            s_copy["base_sql"] = validated.sql
                            s_copy["columns"] = cols
                            s_copy["rows"] = rows[:200]
                            s_copy["row_count"] = row_count
                            s_copy["truncated"] = truncated
                            if kpis:
                                s_copy["kpis"] = kpis
                            if chart_payload:
                                s_copy["chart"] = chart_payload
                            else:
                                s_copy.pop("chart", None)
                            updated_flag = True
                        new_secs.append(s_copy)
                    if updated_flag:
                        payload["sections"] = new_secs
                        now = datetime.now(timezone.utc)
                        payload["last_refreshed_at"] = now.isoformat()
                        report_row.report_json = payload
                        report_row.last_refreshed_at = now
                        persisted = True

    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    return {
        "sql": validated.sql,
        "columns": cols,
        "rows": rows[:200],
        "row_count": row_count,
        "truncated": truncated,
        "chart": chart_payload,
        "kpis": kpis,
        "elapsed_ms": elapsed_ms,
        "persisted": persisted,
    }
