"""Runtime LLM config loader and zero-restart hot-reload helper."""

from typing import Any

from sqlalchemy import desc, select

from metric_pilot.agents.llm import (
    create_chat_model,
    create_chat_model_from_config,
    create_fast_chat_model,
)
from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import LlmConfigModel
from metric_pilot.security.crypto import build_secret_box

logger = get_logger(__name__)


def mask_api_key(key: str | None) -> str:
    """Return a masked preview of an API key safe for admin UI responses."""
    raw = (key or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "*" * len(raw)
    return f"{raw[:4]}***{raw[-4:]}"


async def load_active_llm_pair(
    db_manager: DatabaseManager,
    settings: Settings,
) -> tuple[Any, Any, dict[str, Any]]:
    """Load active strong and fast LLM clients from DB with seamless .env fallback."""
    secret_box = build_secret_box(settings.app_secret_key or settings.jwt_secret_key)
    strong_row: LlmConfigModel | None = None
    fast_row: LlmConfigModel | None = None

    try:
        async with db_manager.session() as session:
            rows = (
                await session.execute(
                    select(LlmConfigModel)
                    .where(LlmConfigModel.is_active.is_(True))
                    .order_by(desc(LlmConfigModel.updated_at))
                )
            ).scalars().all()
        for row in rows:
            if row.tier == "strong" and strong_row is None:
                strong_row = row
            elif row.tier == "fast" and fast_row is None:
                fast_row = row
    except Exception as exc:
        logger.debug("llm_config_load_fallback_to_env", error=str(exc))

    def _build_from_row(row: LlmConfigModel, tier: str) -> Any:
        key = ""
        if row.api_key_encrypted:
            try:
                key = secret_box.decrypt(row.api_key_encrypted)
            except Exception:
                key = ""
        if not key:
            key = settings.llm_fast_api_key or settings.llm_api_key if tier == "fast" else settings.llm_api_key
        return create_chat_model_from_config(
            model_name=row.model_name,
            base_url=row.base_url,
            api_key=key or "not-configured",
            temperature=float(row.temperature or 0.0),
            timeout_seconds=max(5, int(row.timeout_seconds or 60)),
            tier="fast" if tier == "fast" else "strong",
            settings=settings,
        )

    strong_llm = _build_from_row(strong_row, "strong") if strong_row else create_chat_model(settings)
    fast_llm = _build_from_row(fast_row, "fast") if fast_row else create_fast_chat_model(settings)

    meta: dict[str, Any] = {
        "strong": {
            "source": "db" if strong_row else "env",
            "id": strong_row.id if strong_row else None,
            "name": strong_row.name if strong_row else "环境变量默认（LLM_MODEL）",
            "model_name": strong_row.model_name if strong_row else settings.llm_model,
            "base_url": strong_row.base_url if strong_row else settings.llm_base_url,
        },
        "fast": {
            "source": "db" if fast_row else "env",
            "id": fast_row.id if fast_row else None,
            "name": fast_row.name if fast_row else "环境变量默认（LLM_FAST_MODEL）",
            "model_name": fast_row.model_name if fast_row else settings.effective_fast_llm_model,
            "base_url": (
                fast_row.base_url
                if fast_row
                else (settings.llm_fast_base_url or settings.llm_base_url)
            ),
        },
    }
    return strong_llm, fast_llm, meta


async def reload_runtime_llms(
    app: Any,
    db_manager: DatabaseManager,
    settings: Settings,
) -> dict[str, Any]:
    """Hot-reload active Strong and Fast LLMs onto FastAPI app.state without restart."""
    from metric_pilot.agents.orchestrator import make_sql_runner
    from metric_pilot.mcp.server import configure_mcp_runtime

    strong_llm, fast_llm, meta = await load_active_llm_pair(db_manager, settings)
    app.state.llm = strong_llm
    app.state.fast_llm = fast_llm
    app.state.active_llm_meta = meta

    embedding_provider = getattr(app.state, "embedding_provider", None)
    if embedding_provider is not None:
        app.state.sql_runner = make_sql_runner(
            db_manager, embedding_provider, strong_llm, settings, fast_llm=fast_llm
        )
        configure_mcp_runtime(
            db_manager, embedding_provider, strong_llm, settings, fast_llm=fast_llm
        )
    job_runner = getattr(app.state, "job_runner", None)
    if job_runner is not None and hasattr(job_runner, "_llm"):
        job_runner._llm = fast_llm
    return meta
