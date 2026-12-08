"""OpenAI-compatible LLM factory configured from Settings."""

from langchain_openai import ChatOpenAI

from metric_pilot.config.settings import Settings


def create_chat_model(settings: Settings) -> ChatOpenAI:
    """Create a ChatOpenAI instance pointing to the configured OpenAI-compatible provider."""
    return ChatOpenAI(
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key or "not-configured",
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_seconds,
    )
