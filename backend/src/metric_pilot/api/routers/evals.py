"""Admin Online Evaluation Workbench API router."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from metric_pilot.api.dependencies import get_app_settings, get_db_manager, require_admin
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import EvalRunModel
from metric_pilot.evals.service import (
    MAX_DATASET_BYTES,
    list_available_datasets,
    list_eval_runs,
    run_sql_ground_truth_eval,
    save_uploaded_dataset,
    serialize_eval_run,
    start_live_agent_eval,
)
from metric_pilot.security.auth import CurrentUser

evals_router = APIRouter(prefix="/api/admin/evals", tags=["admin-evals"])


class StartEvalRunRequest(BaseModel):
    """Launch a benchmark SQL health check or live Multi-Agent evaluation run."""

    dataset_name: str = Field(..., min_length=1, max_length=128)
    knowledge_base_id: str = Field(default="retail_demo", min_length=1, max_length=64)
    mode: Literal["sql_ground_truth", "live_agent"] = "sql_ground_truth"
    limit: int = Field(default=15, ge=1, le=100)


@evals_router.get("/datasets")
async def get_eval_datasets(
    _admin: Annotated[CurrentUser, Depends(require_admin)],
) -> list[dict[str, Any]]:
    """List available JSON benchmark datasets in the evals directory."""
    return list_available_datasets()


@evals_router.post("/datasets/upload", status_code=201)
async def upload_eval_dataset(
    _admin: Annotated[CurrentUser, Depends(require_admin)],
    file: Annotated[UploadFile, File(...)],
) -> dict[str, Any]:
    """Validate and upload a custom JSON benchmark dataset into evals/."""
    raw = await file.read(MAX_DATASET_BYTES + 1)
    if len(raw) > MAX_DATASET_BYTES:
        raise HTTPException(status_code=400, detail="评测集文件不能超过 512KB")
    try:
        return save_uploaded_dataset(file.filename or "custom_eval.json", raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@evals_router.get("/runs")
async def get_eval_runs(
    _admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> list[dict[str, Any]]:
    """List historical evaluation runs for model comparison and regression tracking."""
    return await list_eval_runs(db_manager, limit=40)


@evals_router.get("/runs/{run_id}")
async def get_eval_run_detail(
    run_id: str,
    _admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, Any]:
    """Fetch a single evaluation run with per-case diagnostic details."""
    async with db_manager.session() as session:
        row = await session.get(EvalRunModel, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="评测记录不存在")
        return serialize_eval_run(row, include_details=True)


@evals_router.post("/runs", status_code=201)
async def create_eval_run(
    request: Request,
    body: StartEvalRunRequest,
    admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Run a zero-token SQL benchmark verification or start a background live agent eval."""
    try:
        if body.mode == "sql_ground_truth":
            return await run_sql_ground_truth_eval(
                db_manager,
                settings,
                dataset_name=body.dataset_name,
                knowledge_base_id=body.knowledge_base_id,
                limit=body.limit,
                created_by=admin.username,
            )
        return await start_live_agent_eval(
            request.app.state,
            dataset_name=body.dataset_name,
            knowledge_base_id=body.knowledge_base_id,
            limit=body.limit,
            created_by=admin.username,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@evals_router.delete("/runs/{run_id}")
async def delete_eval_run(
    run_id: str,
    _admin: Annotated[CurrentUser, Depends(require_admin)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> dict[str, str]:
    """Delete an evaluation run record."""
    async with db_manager.session() as session:
        async with session.begin():
            row = await session.get(EvalRunModel, run_id)
            if row is None:
                raise HTTPException(status_code=404, detail="评测记录不存在")
            await session.delete(row)
    return {"status": "deleted"}
