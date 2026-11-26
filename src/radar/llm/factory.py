"""Build the LLM client from settings."""

from __future__ import annotations

from radar.config import Settings, get_settings
from radar.llm.base import LLMClient
from radar.llm.cache import CachedLLMClient, LLMCache
from radar.llm.claude import ClaudeClient
from radar.llm.openai_client import OpenAIClient

_OPENAI_HINT = "Create one at platform.openai.com > API keys."
_ANTHROPIC_HINT = "Create one at console.anthropic.com > API keys; it starts with sk-ant-."


def key_warning(settings: Settings) -> str | None:
    """Plain-language hint when the configured key is clearly for the wrong provider.

    Only checks the format; it never sends the key anywhere or shows it.
    """
    if settings.llm_provider == "openai" and settings.openai_api_key is not None:
        key = settings.openai_api_key.get_secret_value().strip()
        if key.startswith("sk-ant-"):
            return f"OPENAI_API_KEY looks like an Anthropic key (sk-ant-...). {_OPENAI_HINT}"
        if not key.startswith("sk-"):
            return f"OPENAI_API_KEY does not look like an OpenAI key. {_OPENAI_HINT}"
    if settings.llm_provider == "anthropic" and settings.anthropic_api_key is not None:
        key = settings.anthropic_api_key.get_secret_value().strip()
        if key.startswith("sk-ant-"):
            return None
        if key.startswith("sk-"):
            return f"ANTHROPIC_API_KEY looks like an OpenAI key (sk-...). {_ANTHROPIC_HINT}"
        return f"ANTHROPIC_API_KEY does not look like an Anthropic key. {_ANTHROPIC_HINT}"
    return None


def _live_client(settings: Settings) -> tuple[LLMClient | None, str | None]:
    """Return (client, None) or (None, reason it is offline)."""
    model = settings.resolved_model
    provider = settings.llm_provider
    if provider == "none":
        return None, "provider set to none"
    if provider == "openai":
        if settings.openai_api_key is None:
            return None, "OPENAI_API_KEY not set"
        client = OpenAIClient.create(
            settings.openai_api_key.get_secret_value(),
            model,
            settings.llm_timeout_s,
            base_url=settings.openai_base_url,
        )
        return client, None
    if provider == "anthropic":
        if settings.anthropic_api_key is None:
            return None, "ANTHROPIC_API_KEY not set"
        client = ClaudeClient.for_anthropic(
            settings.anthropic_api_key.get_secret_value(), model, settings.llm_timeout_s
        )
        return client, None
    if provider == "foundry":
        if settings.foundry_api_key is None or not settings.foundry_resource:
            return None, "ANTHROPIC_FOUNDRY_API_KEY or RADAR_FOUNDRY_RESOURCE not set"
        client = ClaudeClient.for_foundry(
            settings.foundry_api_key.get_secret_value(),
            settings.foundry_resource,
            model,
            settings.llm_timeout_s,
        )
        return client, None
    return None, f"unknown provider {provider}"


def get_llm_client(settings: Settings | None = None) -> CachedLLMClient:
    settings = settings or get_settings()
    inner, reason = (None, None) if settings.llm_mode == "offline" else _live_client(settings)
    return CachedLLMClient(
        inner=inner,
        cache=LLMCache(settings.state_db),
        mode=settings.llm_mode,
        model=settings.resolved_model,
        offline_reason=reason,
    )
