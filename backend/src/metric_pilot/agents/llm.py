"""OpenAI-compatible LLM factory configured from Settings or runtime DB configs."""

from typing import Literal

from langchain_openai import ChatOpenAI

from metric_pilot.config.settings import Settings
from metric_pilot.observability.metrics import MetricsCallbackHandler


def create_chat_model_from_config(
    *,
    model_name: str,
    base_url: str,
    api_key: str,
    temperature: float = 0.0,
    timeout_seconds: int = 60,
    tier: Literal["strong", "fast"] = "strong",
    settings: Settings,
) -> ChatOpenAI:
    """Create a ChatOpenAI instance from explicit runtime parameters with cost callbacks."""
    return ChatOpenAI(
        model=model_name,
        base_url=base_url,
        api_key=api_key or "not-configured",
        temperature=temperature,
        timeout=timeout_seconds,
        callbacks=[MetricsCallbackHandler(tier=tier, settings=settings)],
    )


def create_chat_model(settings: Settings) -> ChatOpenAI:
    """Create a ChatOpenAI instance pointing to the configured OpenAI-compatible provider."""
    return create_chat_model_from_config(
        model_name=settings.llm_model,
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key or "not-configured",
        temperature=settings.llm_temperature,
        timeout_seconds=settings.llm_timeout_seconds,
        tier="strong",
        settings=settings,
    )


def create_fast_chat_model(settings: Settings) -> ChatOpenAI:
    """Create a low-latency fast-tier ChatOpenAI model for routing, planning, and first-draft SQL."""
    return create_chat_model_from_config(
        model_name=settings.effective_fast_llm_model,
        base_url=settings.llm_fast_base_url or settings.llm_base_url,
        api_key=settings.llm_fast_api_key or settings.llm_api_key or "not-configured",
        temperature=settings.llm_temperature,
        timeout_seconds=settings.llm_fast_timeout_seconds,
        tier="fast",
        settings=settings,
    )
