"""OpenAI-compatible LLM factory configured from Settings."""

from langchain_openai import ChatOpenAI

from metric_pilot.config.settings import Settings
from metric_pilot.observability.metrics import MetricsCallbackHandler


def create_chat_model(settings: Settings) -> ChatOpenAI:
    """Create a ChatOpenAI instance pointing to the configured OpenAI-compatible provider."""
    return ChatOpenAI(
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key or "not-configured",
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_seconds,
        callbacks=[MetricsCallbackHandler(tier="strong", settings=settings)],
    )


def create_fast_chat_model(settings: Settings) -> ChatOpenAI:
    """Create a low-latency fast-tier ChatOpenAI model for routing, planning, and first-draft SQL."""
    return ChatOpenAI(
        model=settings.effective_fast_llm_model,
        base_url=settings.llm_fast_base_url or settings.llm_base_url,
        api_key=settings.llm_fast_api_key or settings.llm_api_key or "not-configured",
        temperature=settings.llm_temperature,
        timeout=settings.llm_fast_timeout_seconds,
        callbacks=[MetricsCallbackHandler(tier="fast", settings=settings)],
    )
