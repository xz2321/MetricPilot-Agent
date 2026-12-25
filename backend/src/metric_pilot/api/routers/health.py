"""Health check endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from metric_pilot.api.dependencies import get_app_settings, get_db_manager
from metric_pilot.api.schemas import HealthResponse
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager

health_router = APIRouter(prefix="/api", tags=["health"])


@health_router.get("/health", response_model=HealthResponse)
async def health_check(
    request: Request,
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    """Check service availability and PostgreSQL connectivity."""
    db_status = "ok"
    try:
        await db_manager.ping()
    except Exception:
        db_status = "unreachable"

    active_meta = getattr(request.app.state, "active_llm_meta", None) or {}
    strong_model = (active_meta.get("strong") or {}).get("model_name") or settings.llm_model
    fast_model = (active_meta.get("fast") or {}).get("model_name") or settings.effective_fast_llm_model

    return HealthResponse(
        status="ok" if db_status == "ok" else "degraded",
        database=db_status,
        embedding_provider=settings.embedding_provider,
        llm_model=strong_model,
        llm_fast_model=fast_model,
    )
