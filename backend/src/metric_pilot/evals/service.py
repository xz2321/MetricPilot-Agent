"""Online evaluation workbench: dataset discovery, SQL ground-truth checks, and live agent evals."""

import asyncio
import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from metric_pilot.agents.orchestrator import OrchestratorContext, OrchestratorState
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.datasources.external_db import resolve_query_executor
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import EvalRunModel
from metric_pilot.db.repositories import MetadataRepository
from metric_pilot.observability.metrics import TokenUsageTracker, current_usage_tracker
from metric_pilot.scripts.evaluate import _match_rows_bipartite, _values_match
from metric_pilot.security.sql_guard import validate_and_rewrite_sql

logger = get_logger(__name__)

_BG_EVAL_TASKS: set[asyncio.Task[Any]] = set()
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _find_evals_dir() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if parent == here.parent:
            continue
        candidate = parent / "evals"
        if candidate.resolve() == here.parent:
            continue
        if candidate.is_dir() and any(candidate.glob("*.json")):
            return candidate
    container_evals = Path("/app/evals")
    if container_evals.is_dir():
        return container_evals
    return here.parents[4] / "evals"


def list_available_datasets() -> list[dict[str, Any]]:
    """List valid benchmark JSON datasets under `<repo_root>/evals/`."""
    evals_dir = _find_evals_dir()
    if not evals_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(evals_dir.glob("*.json")):
        if path.name.endswith("_report.json") or path.name == "latest_report.json":
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        cases = raw.get("cases") if isinstance(raw, dict) else (raw if isinstance(raw, list) else None)
        if not isinstance(cases, list) or not cases:
            continue
        valid_cases = [c for c in cases if isinstance(c, dict) and c.get("query")]
        if not valid_cases:
            continue
        items.append(
            {
                "name": path.name,
                "label": str(raw.get("dataset") or path.stem) if isinstance(raw, dict) else path.stem,
                "version": str(raw.get("version") or "1.0") if isinstance(raw, dict) else "1.0",
                "knowledge_base_id": (
                    str(raw.get("knowledge_base_id") or "retail_demo")
                    if isinstance(raw, dict)
                    else "retail_demo"
                ),
                "total_cases": len(valid_cases),
                "gold_sql_cases": sum(
                    1 for c in valid_cases if (c.get("gold_sql") or c.get("ground_truth_sql"))
                ),
            }
        )
    return items


def load_dataset_cases(dataset_name: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Load validated benchmark cases safely without path traversal."""
    safe_name = Path(dataset_name).name
    if safe_name != dataset_name or not safe_name.endswith(".json"):
        raise ValueError("评测集文件名不合法")
    evals_dir = _find_evals_dir()
    target = (evals_dir / safe_name).resolve()
    if target.parent != evals_dir.resolve() or not target.is_file():
        raise FileNotFoundError(f"评测集 {safe_name} 不存在")
    raw = json.loads(target.read_text(encoding="utf-8"))
    cases = raw.get("cases") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    valid = [c for c in cases if isinstance(c, dict) and c.get("query")]
    if limit is not None and limit > 0:
        return valid[:limit]
    return valid


def _estimate_numeric_faithfulness(answer: str, rows: list[dict[str, Any]]) -> float:
    """Lightweight deterministic check of how many answer numbers appear in queried rows."""
    if not answer or not rows:
        return 1.0
    row_nums: list[float] = []
    for row in rows[:200]:
        for val in row.values():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                row_nums.append(float(val))
            elif isinstance(val, str):
                try:
                    row_nums.append(float(val))
                except ValueError:
                    continue
    if not row_nums:
        return 1.0
    ans_nums: list[float] = []
    for token in _NUM_RE.findall(answer.replace(",", "")):
        try:
            n = float(token)
        except ValueError:
            continue
        if abs(n) < 10 or (2020 <= n <= 2030 and n.is_integer()):
            continue
        ans_nums.append(n)
    if not ans_nums:
        return 1.0
    matched = sum(1 for an in ans_nums if any(_values_match(an, rn, tol=1.0) for rn in row_nums))
    return round(matched / len(ans_nums), 4)


def serialize_eval_run(row: EvalRunModel, *, include_details: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "dataset_name": row.dataset_name,
        "knowledge_base_id": row.knowledge_base_id,
        "model_label": row.model_label,
        "mode": row.mode,
        "status": row.status,
        "total_cases": row.total_cases,
        "passed_cases": row.passed_cases,
        "pass_rate": round(float(row.pass_rate or 0.0), 4),
        "avg_faithfulness": round(float(row.avg_faithfulness or 0.0), 4),
        "avg_latency_ms": int(row.avg_latency_ms or 0),
        "total_tokens": int(row.total_tokens or 0),
        "estimated_cost_cny": round(float(row.estimated_cost_cny or 0.0), 4),
        "created_by": row.created_by,
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }
    if include_details:
        data["details"] = list(row.details_json or [])
    return data


async def run_sql_ground_truth_eval(
    db_manager: DatabaseManager,
    settings: Settings,
    *,
    dataset_name: str,
    knowledge_base_id: str,
    limit: int | None = 20,
    model_label: str = "SQL 基准健康校验 (0 Token)",
    created_by: str = "admin",
) -> dict[str, Any]:
    """Execute benchmark gold_sql statements read-only to verify dataset & schema health."""
    cases = load_dataset_cases(dataset_name, limit=limit)
    sql_cases = [c for c in cases if (c.get("gold_sql") or c.get("ground_truth_sql"))]
    if not sql_cases:
        raise ValueError("所选评测集不包含可执行的基础 gold_sql 题目")

    async with db_manager.session() as session:
        repo = MetadataRepository(session)
        scope = await repo.get_knowledge_base_scope(knowledge_base_id)
    if scope is None:
        raise ValueError(f"知识库 {knowledge_base_id} 不存在")

    details: list[dict[str, Any]] = []
    passed = 0
    total_ms = 0

    async with db_manager.session() as dw_session:
        executor = resolve_query_executor(scope, dw_session, settings)
        for idx, case in enumerate(sql_cases):
            cid = str(case.get("id") or f"case_{idx + 1}")
            query_text = str(case.get("query") or "")
            gold_sql = str(case.get("gold_sql") or case.get("ground_truth_sql") or "").strip()
            t0 = time.perf_counter()
            try:
                dialect = (
                    scope.dialect
                    if scope.dialect in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
                    else "postgres"
                )
                validated = validate_and_rewrite_sql(
                    gold_sql,
                    dialect=dialect,  # type: ignore[arg-type]
                    allowed_tables=set(scope.allowed_tables),
                    allowed_schema=scope.schema_name,
                    max_rows=200,
                )
                res = await executor.execute(
                    validated.sql,
                    effective_limit=validated.effective_limit,
                    check_truncation=validated.check_truncation,
                )
                rows_list = list(res.get("rows") or [])
                elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
                total_ms += elapsed_ms
                passed += 1
                details.append(
                    {
                        "id": cid,
                        "category": str(case.get("category") or ""),
                        "query": query_text,
                        "passed": True,
                        "faithfulness": 1.0,
                        "latency_ms": elapsed_ms,
                        "row_count": len(rows_list),
                        "sql": validated.sql,
                        "error": None,
                    }
                )
            except Exception as exc:
                elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
                total_ms += elapsed_ms
                details.append(
                    {
                        "id": cid,
                        "category": str(case.get("category") or ""),
                        "query": query_text,
                        "passed": False,
                        "faithfulness": 0.0,
                        "latency_ms": elapsed_ms,
                        "row_count": 0,
                        "sql": gold_sql,
                        "error": str(exc)[:300],
                    }
                )

    total = len(details)
    run_row = EvalRunModel(
        id=f"eval_{uuid.uuid4().hex[:12]}",
        dataset_name=dataset_name,
        knowledge_base_id=knowledge_base_id,
        model_label=model_label,
        mode="sql_ground_truth",
        status="completed",
        total_cases=total,
        passed_cases=passed,
        pass_rate=round(passed / total, 4) if total else 0.0,
        avg_faithfulness=round(passed / total, 4) if total else 0.0,
        avg_latency_ms=int(total_ms / total) if total else 0,
        total_tokens=0,
        estimated_cost_cny=0.0,
        details_json=details,
        created_by=created_by,
        completed_at=datetime.now(timezone.utc),
    )
    async with db_manager.session() as session:
        async with session.begin():
            session.add(run_row)
            await session.flush()
            serialized = serialize_eval_run(run_row, include_details=True)
    return serialized


async def _execute_live_eval_task(
    run_id: str,
    app_state: Any,
    cases: list[dict[str, Any]],
    knowledge_base_id: str,
) -> None:
    db_manager: DatabaseManager = app_state.db_manager
    settings: Settings = app_state.settings
    orchestrator_graph = app_state.orchestrator_graph
    sql_runner = app_state.sql_runner
    mcp_client = app_state.mcp_client
    llm = app_state.llm
    fast_llm = getattr(app_state, "fast_llm", None) or llm

    details: list[dict[str, Any]] = []
    passed = 0
    total_ms = 0
    faith_sum = 0.0
    total_tokens = 0
    total_cost = 0.0

    try:
        async with db_manager.session() as meta_session:
            repo = MetadataRepository(meta_session)
            scope = await repo.get_knowledge_base_scope(knowledge_base_id)
            catalog = await repo.get_knowledge_base_catalog(knowledge_base_id)
        if scope is None or catalog is None:
            raise ValueError(f"知识库 {knowledge_base_id} 不存在")

        catalog_summary = json.dumps(catalog, ensure_ascii=False, default=str)

        async with db_manager.session() as dw_session:
            executor = resolve_query_executor(scope, dw_session, settings)

            for idx, case in enumerate(cases):
                cid = str(case.get("id") or f"case_{idx + 1}")
                query_text = str(case.get("query") or "")
                gold_sql = str(case.get("gold_sql") or case.get("ground_truth_sql") or "").strip()
                t0 = time.perf_counter()
                tracker = TokenUsageTracker()
                tok = current_usage_tracker.set(tracker)
                case_passed = False
                case_error: str | None = None
                case_faith = 0.0
                actual_rows: list[dict[str, Any]] = []
                sql_used = ""
                try:
                    graph_input = OrchestratorState(
                        query=query_text,
                        knowledge_base_id=knowledge_base_id,
                        knowledge_base_name=catalog["name"],
                        catalog_summary=catalog_summary,
                        conversation_history=[],
                        user_id="eval_runner",
                        is_admin=True,
                        user_department_ids=[],
                        mcp_config=None,
                        enabled_mcp_tools=[],
                        allow_clarification=False,
                        clarification_round=0,
                        max_clarification_rounds=0,
                        report_mode=False,
                        autonomous_mode=False,
                    )
                    ctx = OrchestratorContext(
                        llm=llm,
                        fast_llm=fast_llm,
                        sql_runner=sql_runner,
                        mcp_client=mcp_client,
                        mcp_configs=[],
                        max_clarification_rounds=0,
                    )
                    final_answer = ""
                    async for chunk in orchestrator_graph.astream(
                        input=graph_input,
                        config={"configurable": {"thread_id": f"eval_{run_id}_{cid}"}},
                        context=ctx,
                        stream_mode="custom",
                    ):
                        if not isinstance(chunk, dict):
                            continue
                        etype = chunk.get("type")
                        if etype == "sql" and chunk.get("sql"):
                            sql_used = str(chunk["sql"])
                        elif etype == "result" and isinstance(chunk.get("rows"), list):
                            actual_rows = list(chunk["rows"])
                        elif etype == "answer" and chunk.get("message"):
                            final_answer = str(chunk["message"])

                    case_faith = _estimate_numeric_faithfulness(final_answer, actual_rows)
                    if gold_sql:
                        dialect = (
                            scope.dialect
                            if scope.dialect
                            in {"mysql", "starrocks", "doris", "clickhouse", "mssql"}
                            else "postgres"
                        )
                        validated = validate_and_rewrite_sql(
                            gold_sql,
                            dialect=dialect,  # type: ignore[arg-type]
                            allowed_tables=set(scope.allowed_tables),
                            allowed_schema=scope.schema_name,
                            max_rows=200,
                        )
                        gold_res = await executor.execute(
                            validated.sql,
                            effective_limit=validated.effective_limit,
                            check_truncation=validated.check_truncation,
                        )
                        expected_rows = list(gold_res.get("rows") or [])
                        if not expected_rows and not actual_rows:
                            case_passed = True
                        elif actual_rows and expected_rows:
                            case_passed = _match_rows_bipartite(actual_rows, expected_rows, tol=0.5)
                    else:
                        case_passed = bool(final_answer or actual_rows)
                except Exception as exc:
                    case_error = str(exc)[:300]
                finally:
                    current_usage_tracker.reset(tok)

                elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
                total_ms += elapsed_ms
                faith_sum += case_faith
                total_tokens += tracker.total_tokens
                total_cost += tracker.estimated_cost_cny
                if case_passed:
                    passed += 1
                details.append(
                    {
                        "id": cid,
                        "category": str(case.get("category") or ""),
                        "query": query_text,
                        "passed": case_passed,
                        "faithfulness": case_faith,
                        "latency_ms": elapsed_ms,
                        "row_count": len(actual_rows),
                        "sql": sql_used,
                        "error": case_error,
                    }
                )

        total = len(details)
        async with db_manager.session() as session:
            async with session.begin():
                row = await session.get(EvalRunModel, run_id)
                if row is not None:
                    row.status = "completed"
                    row.total_cases = total
                    row.passed_cases = passed
                    row.pass_rate = round(passed / total, 4) if total else 0.0
                    row.avg_faithfulness = round(faith_sum / total, 4) if total else 0.0
                    row.avg_latency_ms = int(total_ms / total) if total else 0
                    row.total_tokens = total_tokens
                    row.estimated_cost_cny = round(total_cost, 4)
                    row.details_json = details
                    row.completed_at = datetime.now(timezone.utc)
    except Exception as exc:
        logger.warning("live_eval_failed", run_id=run_id, error=str(exc))
        async with db_manager.session() as session:
            async with session.begin():
                row = await session.get(EvalRunModel, run_id)
                if row is not None:
                    row.status = "failed"
                    row.error_message = str(exc)[:500]
                    row.details_json = details
                    row.completed_at = datetime.now(timezone.utc)


async def start_live_agent_eval(
    app_state: Any,
    *,
    dataset_name: str,
    knowledge_base_id: str,
    limit: int = 10,
    created_by: str = "admin",
) -> dict[str, Any]:
    """Create a running EvalRun record and execute the agent benchmark asynchronously."""
    cases = load_dataset_cases(dataset_name, limit=max(1, min(limit, 50)))
    if not cases:
        raise ValueError("所选评测集为空")

    active_meta = getattr(app_state, "active_llm_meta", None) or {}
    settings: Settings = app_state.settings
    model_label = str(
        active_meta.get("model_name")
        or active_meta.get("name")
        or getattr(settings, "llm_model", "")
        or "Active LLM"
    )
    run_id = f"eval_{uuid.uuid4().hex[:12]}"
    run_row = EvalRunModel(
        id=run_id,
        dataset_name=dataset_name,
        knowledge_base_id=knowledge_base_id,
        model_label=model_label[:128],
        mode="live_agent",
        status="running",
        total_cases=len(cases),
        created_by=created_by,
    )
    async with app_state.db_manager.session() as session:
        async with session.begin():
            session.add(run_row)
            await session.flush()
            serialized = serialize_eval_run(run_row, include_details=True)

    task = asyncio.create_task(
        _execute_live_eval_task(run_id, app_state, cases, knowledge_base_id)
    )
    _BG_EVAL_TASKS.add(task)
    task.add_done_callback(_BG_EVAL_TASKS.discard)
    return serialized


async def list_eval_runs(db_manager: DatabaseManager, limit: int = 30) -> list[dict[str, Any]]:
    async with db_manager.session() as session:
        rows = (
            (
                await session.execute(
                    select(EvalRunModel).order_by(EvalRunModel.created_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
    return [serialize_eval_run(r, include_details=False) for r in rows]


MAX_DATASET_BYTES = 512 * 1024
_MAX_DATASET_BYTES = MAX_DATASET_BYTES
_SAFE_DATASET_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def save_uploaded_dataset(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    """Validate and persist a custom JSON evaluation benchmark file under evals/."""
    if not raw_bytes:
        raise ValueError("上传的评测集文件为空")
    if len(raw_bytes) > _MAX_DATASET_BYTES:
        raise ValueError("评测集文件不能超过 512KB")

    base_name = Path(filename or "custom_eval.json").name
    if not base_name.lower().endswith(".json"):
        raise ValueError("仅支持 .json 格式的评测集文件")

    try:
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"JSON 解析失败：{exc}") from exc

    cases = parsed.get("cases") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else None)
    if not isinstance(cases, list) or not cases:
        raise ValueError("JSON 必须包含非空的题目数组（顶层数组或 cases 字段）")
    valid_cases = [c for c in cases if isinstance(c, dict) and str(c.get("query") or "").strip()]
    if not valid_cases:
        raise ValueError("评测集中至少需要 1 条包含 query 字段的题目")

    stem = _SAFE_DATASET_NAME_RE.sub("_", Path(base_name).stem).strip("._-") or "custom_eval"
    if stem.endswith("_report"):
        stem = f"{stem}_ds"
    safe_filename = f"{stem[:80]}.json"

    evals_dir = _find_evals_dir()
    evals_dir.mkdir(parents=True, exist_ok=True)
    target = (evals_dir / safe_filename).resolve()
    if target.parent != evals_dir.resolve():
        raise ValueError("非法的评测集文件名")

    normalized: dict[str, Any] = (
        dict(parsed)
        if isinstance(parsed, dict)
        else {"dataset": stem, "version": "1.0", "knowledge_base_id": "retail_demo", "cases": valid_cases}
    )
    normalized["cases"] = valid_cases
    target.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "name": safe_filename,
        "label": str(normalized.get("dataset") or stem),
        "version": str(normalized.get("version") or "1.0"),
        "knowledge_base_id": str(normalized.get("knowledge_base_id") or "retail_demo"),
        "total_cases": len(valid_cases),
        "gold_sql_cases": sum(
            1 for c in valid_cases if (c.get("gold_sql") or c.get("ground_truth_sql"))
        ),
    }
