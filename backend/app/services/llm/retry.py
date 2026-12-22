"""Provider-independent bounded retry for transient LLM failures.

Kept separate from any single provider so the same policy (retry
timeouts and provider errors, never retry configuration errors) applies
uniformly regardless of which LLMProvider is in use.
"""
from __future__ import annotations

from collections.abc import Callable

from app.core.logging import get_logger, log_extra
from app.services.llm.errors import LLMConfigurationError, LLMError
from app.services.llm.types import LLMResponse

logger = get_logger(__name__)


def call_with_retry(fn: Callable[[], LLMResponse], *, max_retries: int, provider_name: str) -> LLMResponse:
    """Call `fn` (a zero-arg thunk performing one provider request), retrying
    up to `max_retries` additional times on LLMError. LLMConfigurationError
    is never retried — a missing API key or unknown model name will not
    fix itself on the next attempt.
    """
    attempt = 0
    last_error: LLMError | None = None
    while attempt <= max_retries:
        try:
            return fn()
        except LLMConfigurationError:
            raise
        except LLMError as exc:
            last_error = exc
            logger.warning(
                "LLM call failed, will retry" if attempt < max_retries else "LLM call failed, retries exhausted",
                extra=log_extra(provider=provider_name, attempt=attempt, max_retries=max_retries, error=str(exc)),
            )
            attempt += 1

    assert last_error is not None
    raise last_error
