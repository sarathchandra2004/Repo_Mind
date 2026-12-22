"""Structured-output extraction: call a provider, parse JSON, validate
against a Pydantic schema, and retry with a corrective message on failure
(docs/ARCHITECTURE.md §5.3 — "structured-output validation with bounded
retry"). Never retries blindly with the identical prompt after a content
failure; each retry tells the model what was wrong with its previous
attempt.

Transport-level failures (timeout, provider error) share the same bounded
attempt count as content-validation failures — retried with the same
messages, no corrective text needed. Callers should NOT also wrap this
function in app.services.llm.retry.call_with_retry: that would multiply
the attempt count instead of sharing it.
"""
from __future__ import annotations

import json
from dataclasses import replace

from pydantic import BaseModel, ValidationError

from app.core.logging import get_logger, log_extra
from app.services.llm.base import LLMProvider
from app.services.llm.errors import LLMConfigurationError, LLMError, LLMResponseTooLargeError, LLMStructuredOutputError
from app.services.llm.types import LLMMessage, LLMRequest, LLMResponse

logger = get_logger(__name__)


def _extract_json_object(text: str) -> str:
    """Models often wrap JSON in prose or code fences; take the first
    top-level {...} span rather than assuming the whole response is bare
    JSON.
    """
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found in model response")
    return text[start : end + 1]


def generate_structured(
    provider: LLMProvider,
    request: LLMRequest,
    *,
    response_model: type[BaseModel],
    max_retries: int,
    max_output_chars: int,
) -> tuple[BaseModel, LLMResponse]:
    """Returns the validated model instance alongside the raw LLMResponse
    from whichever attempt succeeded (callers need the raw response for
    token-usage/provider metadata).
    """
    messages: list[LLMMessage] = list(request.messages)
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        attempt_request = replace(request, messages=tuple(messages))
        is_last_attempt = attempt == max_retries

        try:
            response = provider.complete(attempt_request)
        except LLMConfigurationError:
            raise  # never retryable: a bad config won't fix itself
        except LLMError as exc:
            last_error = exc
            logger.warning(
                "LLM call failed" if not is_last_attempt else "LLM call failed, retries exhausted",
                extra=log_extra(attempt=attempt, max_retries=max_retries, error=str(exc)),
            )
            if is_last_attempt:
                break
            continue  # retry with identical messages; this was a transport failure, not a content one

        if len(response.text) > max_output_chars:
            raise LLMResponseTooLargeError(
                f"Provider response of {len(response.text)} chars exceeds the {max_output_chars}-char bound."
            )

        try:
            raw_json = _extract_json_object(response.text)
            parsed = json.loads(raw_json)
            validated = response_model.model_validate(parsed)
            return validated, response
        except (ValueError, json.JSONDecodeError, ValidationError) as exc:
            last_error = exc
            logger.warning(
                "Structured output failed validation" if not is_last_attempt else "Structured output retries exhausted",
                extra=log_extra(attempt=attempt, max_retries=max_retries, error=str(exc)),
            )
            if is_last_attempt:
                break
            messages.append(LLMMessage(role="assistant", content=response.text))
            messages.append(
                LLMMessage(
                    role="user",
                    content=(
                        "Your previous response was not valid JSON matching the required schema. "
                        f"Validation error: {exc}. Respond again with ONLY a single valid JSON object "
                        "matching the required schema — no prose, no markdown code fences."
                    ),
                )
            )

    if isinstance(last_error, LLMError):
        # Retries were exhausted purely on transport failures (timeout,
        # provider error) — preserve that error type so callers can tell
        # "the provider never produced a parseable response" apart from
        # "the provider responded but its content didn't validate".
        raise last_error

    raise LLMStructuredOutputError(
        f"Model output did not validate against {response_model.__name__} "
        f"after {max_retries + 1} attempt(s): {last_error}"
    ) from last_error
