"""Tests for app/services/llm/ollama_provider.py against mocked HTTP —
no real Ollama service required. Covers the machine-independence
scenarios in docs/DEVELOPMENT_PLAN.md's portability requirements:
configurable endpoints, an unreachable/missing Ollama service, and a
missing model — each must raise a meaningful LLMError subclass rather
than a raw httpx exception or a silent fabricated response.
"""
import httpx
import pytest

from app.services.llm.errors import LLMConfigurationError, LLMProviderError, LLMTimeoutError
from app.services.llm.ollama_provider import OllamaProvider
from app.services.llm.types import LLMMessage, LLMRequest

REQUEST = LLMRequest(
    messages=(LLMMessage(role="user", content="hi"),),
    model="llama3.1:8b",
    max_output_tokens=10,
)


def test_empty_base_url_raises_configuration_error():
    with pytest.raises(LLMConfigurationError):
        OllamaProvider(base_url="", timeout_seconds=5.0)


def test_complete_sends_request_to_the_configured_base_url(respx_mock):
    # REPOMIND_OLLAMA_BASE_URL is the only thing that determines where
    # this goes -- changing it (Docker service name, host-gateway alias,
    # a remote host, ...) requires no code change.
    route = respx_mock.post("http://some-other-host:11434/api/chat").mock(
        return_value=httpx.Response(
            200, json={"message": {"content": "pong"}, "prompt_eval_count": 3, "eval_count": 1}
        )
    )
    provider = OllamaProvider(base_url="http://some-other-host:11434", timeout_seconds=5.0)

    response = provider.complete(REQUEST)

    assert route.called
    assert response.text == "pong"
    assert response.provider == "ollama"


def test_unreachable_service_raises_provider_error_not_a_raw_httpx_exception(respx_mock):
    # Mirrors the reported bug: REPOMIND_OLLAMA_BASE_URL pointing at a
    # Compose service/hostname that doesn't exist or isn't running.
    respx_mock.post("http://ollama:11434/api/chat").mock(side_effect=httpx.ConnectError("Connection refused"))
    provider = OllamaProvider(base_url="http://ollama:11434", timeout_seconds=5.0)

    with pytest.raises(LLMProviderError, match="Could not reach Ollama"):
        provider.complete(REQUEST)


def test_timeout_raises_llm_timeout_error(respx_mock):
    respx_mock.post("http://ollama:11434/api/chat").mock(side_effect=httpx.TimeoutException("timed out"))
    provider = OllamaProvider(base_url="http://ollama:11434", timeout_seconds=5.0)

    with pytest.raises(LLMTimeoutError):
        provider.complete(REQUEST)


def test_missing_model_raises_provider_error_with_ollamas_message(respx_mock):
    # The actual error Ollama returns when the configured model hasn't
    # been pulled yet (REPOMIND_LLM_MODEL set to something never
    # `ollama pull`-ed).
    respx_mock.post("http://ollama:11434/api/chat").mock(
        return_value=httpx.Response(404, json={"error": "model 'llama3.1:8b' not found"})
    )
    provider = OllamaProvider(base_url="http://ollama:11434", timeout_seconds=5.0)

    with pytest.raises(LLMProviderError, match="not found"):
        provider.complete(REQUEST)


def test_malformed_response_envelope_raises_provider_error(respx_mock):
    respx_mock.post("http://ollama:11434/api/chat").mock(return_value=httpx.Response(200, json={"unexpected": True}))
    provider = OllamaProvider(base_url="http://ollama:11434", timeout_seconds=5.0)

    with pytest.raises(LLMProviderError, match="malformed"):
        provider.complete(REQUEST)
