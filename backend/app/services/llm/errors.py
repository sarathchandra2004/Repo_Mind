"""LLM-gateway error hierarchy.

Deliberately separate from app.core.errors.AppError: Phase 3A adds no new
HTTP-facing API surface (docs/DEVELOPMENT_PLAN.md Phase 3 — "APIs: none
new for end users yet"), so these are internal service errors only.
"""


class LLMError(Exception):
    """Base class for all LLM provider/gateway errors."""


class LLMConfigurationError(LLMError):
    """Provider is misconfigured: missing API key, unknown provider name, ..."""


class LLMTimeoutError(LLMError):
    """The provider did not respond within the configured timeout."""


class LLMProviderError(LLMError):
    """The provider was reached but returned an error: bad HTTP status,
    malformed response envelope, or similar.
    """


class LLMResponseTooLargeError(LLMError):
    """The provider's response exceeded the configured output bound."""


class LLMStructuredOutputError(LLMError):
    """The model's output could not be parsed/validated against the
    expected schema after exhausting the configured retries.
    """
