"""Tests for app/services/llm/structured.py's unified bounded-retry loop,
covering both transport failures (timeout/provider error) and content/
schema validation failures sharing the same attempt budget.
"""
import pytest
from pydantic import BaseModel

from app.services.llm.errors import LLMProviderError, LLMResponseTooLargeError, LLMStructuredOutputError
from app.services.llm.structured import generate_structured
from app.services.llm.types import LLMMessage, LLMRequest
from tests.fixtures.mock_llm import MockLLMProvider, make_text_response


class _Thing(BaseModel):
    value: int


def _request() -> LLMRequest:
    return LLMRequest(
        messages=(LLMMessage(role="user", content="give me a thing"),),
        model="mock-model",
        max_output_tokens=100,
    )


def test_generate_structured_succeeds_on_first_valid_response():
    provider = MockLLMProvider([make_text_response('{"value": 42}')])
    result, response = generate_structured(
        provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000
    )
    assert result.value == 42
    assert response.text == '{"value": 42}'
    assert provider.call_count == 1


def test_generate_structured_extracts_json_from_surrounding_prose():
    provider = MockLLMProvider([make_text_response('Sure! Here you go:\n```json\n{"value": 7}\n```')])
    result, _ = generate_structured(
        provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000
    )
    assert result.value == 7


def test_generate_structured_retries_transport_failure_then_succeeds():
    provider = MockLLMProvider(
        [LLMProviderError("flaky"), make_text_response('{"value": 1}')]
    )
    result, _ = generate_structured(
        provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000
    )
    assert result.value == 1
    assert provider.call_count == 2


def test_generate_structured_exhausts_retries_on_transport_failure_raises_original_type():
    provider = MockLLMProvider([LLMProviderError("down"), LLMProviderError("still down"), LLMProviderError("nope")])
    with pytest.raises(LLMProviderError):
        generate_structured(provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000)
    assert provider.call_count == 3


def test_generate_structured_retries_invalid_json_with_corrective_message():
    provider = MockLLMProvider([make_text_response("not json at all"), make_text_response('{"value": 9}')])
    result, _ = generate_structured(
        provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000
    )
    assert result.value == 9
    assert provider.call_count == 2
    # The retried request appended a corrective assistant/user pair.
    second_request = provider.requests[1]
    assert len(second_request.messages) == len(_request().messages) + 2
    assert "did not" in second_request.messages[-1].content.lower() or "valid" in second_request.messages[-1].content.lower()


def test_generate_structured_retries_schema_mismatch_with_corrective_message():
    provider = MockLLMProvider([make_text_response('{"value": "not-an-int"}'), make_text_response('{"value": 3}')])
    result, _ = generate_structured(
        provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000
    )
    assert result.value == 3


def test_generate_structured_exhausts_retries_on_bad_content_raises_structured_output_error():
    provider = MockLLMProvider([make_text_response("garbage")] * 3)
    with pytest.raises(LLMStructuredOutputError):
        generate_structured(provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=1000)
    assert provider.call_count == 3


def test_generate_structured_response_too_large_is_not_retried():
    provider = MockLLMProvider([make_text_response('{"value": 1}')])
    with pytest.raises(LLMResponseTooLargeError):
        generate_structured(provider, _request(), response_model=_Thing, max_retries=2, max_output_chars=5)
    assert provider.call_count == 1
