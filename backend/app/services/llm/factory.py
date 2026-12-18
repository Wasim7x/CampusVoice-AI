"""Choose the LLM provider from settings. This is the only place that knows the vendor names."""

from app.core.config import Settings
from app.services.llm.base import LLMProvider
from app.services.llm.mock import MockLLMProvider, UnconfiguredLLMProvider
from app.services.llm.openai_compatible import PROVIDER_BASE_URLS, OpenAICompatibleProvider


def create_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockLLMProvider()

    if not settings.llm_ready:
        return UnconfiguredLLMProvider(settings.llm_provider, settings.config_warnings())

    api_key = settings.api_key_for(settings.llm_provider)
    assert api_key is not None  # guaranteed by llm_ready
    return OpenAICompatibleProvider(
        name=settings.llm_provider,
        base_url=settings.llm_base_url.strip() or PROVIDER_BASE_URLS[settings.llm_provider],
        api_key=api_key.get_secret_value(),
        model=settings.llm_model.strip(),
        temperature=settings.llm_temperature,
        max_tokens=settings.llm_max_tokens,
        timeout_seconds=settings.llm_timeout_seconds,
    )
