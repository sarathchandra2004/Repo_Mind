"""DB-free tests for app/services/llm/factory.py's environment-based
provider selection (no hardcoded credentials, no SDK).
"""
import pytest

from app.core.config import Settings
from app.services.llm.claude_provider import ClaudeProvider
from app.services.llm.errors import LLMConfigurationError
from app.services.llm.factory import build_provider
from app.services.llm.ollama_provider import OllamaProvider


def test_build_provider_defaults_to_ollama():
    settings = Settings(llm_provider="ollama", ollama_base_url="http://localhost:11434")
    provider = build_provider(settings)
    assert isinstance(provider, OllamaProvider)
    assert provider.name == "ollama"


def test_build_provider_builds_claude_when_api_key_present():
    settings = Settings(llm_provider="claude", anthropic_api_key="sk-ant-test-not-real")
    provider = build_provider(settings)
    assert isinstance(provider, ClaudeProvider)
    assert provider.name == "claude"


def test_build_provider_claude_without_api_key_raises_configuration_error():
    settings = Settings(llm_provider="claude", anthropic_api_key=None)
    with pytest.raises(LLMConfigurationError):
        build_provider(settings)


def test_build_provider_unknown_provider_name_raises_configuration_error():
    settings = Settings(llm_provider="not-a-real-provider")
    with pytest.raises(LLMConfigurationError):
        build_provider(settings)


def test_settings_never_hardcodes_an_api_key_default():
    assert Settings().anthropic_api_key is None
