"""DB-free tests for app/services/llm/retry.py's standalone bounded-retry
helper. Not used by generation.py (which shares one bounded loop with
structured-output validation in structured.py — see that module's
docstring) but kept as a general-purpose utility with its own coverage.
"""
import pytest

from app.services.llm.errors import LLMConfigurationError, LLMProviderError
from app.services.llm.retry import call_with_retry
from app.services.llm.types import LLMUsage
from tests.fixtures.mock_llm import make_text_response


def test_call_with_retry_returns_first_success_without_retrying():
    calls = []

    def fn():
        calls.append(1)
        return make_text_response("ok")

    result = call_with_retry(fn, max_retries=2, provider_name="mock")
    assert result.text == "ok"
    assert len(calls) == 1


def test_call_with_retry_retries_on_llm_error_then_succeeds():
    attempts = {"count": 0}

    def fn():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise LLMProviderError("transient failure")
        return make_text_response("eventually ok")

    result = call_with_retry(fn, max_retries=2, provider_name="mock")
    assert result.text == "eventually ok"
    assert attempts["count"] == 3


def test_call_with_retry_raises_last_error_after_exhausting_retries():
    def fn():
        raise LLMProviderError("always fails")

    with pytest.raises(LLMProviderError):
        call_with_retry(fn, max_retries=2, provider_name="mock")


def test_call_with_retry_never_retries_configuration_error():
    attempts = {"count": 0}

    def fn():
        attempts["count"] += 1
        raise LLMConfigurationError("bad config")

    with pytest.raises(LLMConfigurationError):
        call_with_retry(fn, max_retries=5, provider_name="mock")
    assert attempts["count"] == 1
