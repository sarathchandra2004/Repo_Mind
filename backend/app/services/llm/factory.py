"""Environment-based provider selection — no hardcoded credentials, no
assumption that Ollama and Claude expose identical APIs
(docs/DEVELOPMENT_PLAN.md Phase 3).
"""
from __future__ import annotations

from app.core.config import Settings
from app.services.llm.base import LLMProvider
from app.services.llm.claude_provider import ClaudeProvider
from app.services.llm.errors import LLMConfigurationError
from app.services.llm.ollama_provider import OllamaProvider


def build_provider(settings: Settings) -> LLMProvider:
    provider_name = settings.llm_provider.lower()
    if provider_name == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            timeout_seconds=settings.llm_request_timeout_seconds,
        )
    if provider_name == "claude":
        return ClaudeProvider(
            api_key=settings.anthropic_api_key,
            base_url=settings.anthropic_api_base_url,
            api_version=settings.anthropic_api_version,
            timeout_seconds=settings.llm_request_timeout_seconds,
        )
    raise LLMConfigurationError(
        f"Unknown REPOMIND_LLM_PROVIDER '{settings.llm_provider}'; expected 'ollama' or 'claude'."
    )
