"""Provider abstraction every LLM backend (Ollama, Claude, ...) implements.

Deliberately thin: one method, provider-independent request/response
types (types.py), and no assumption that providers share a wire format
(docs/TECH_STACK.md explicitly rejects LangChain/LlamaIndex for this —
"a thin, fully-understood, custom abstraction is preferable").
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from app.services.llm.types import LLMRequest, LLMResponse


class LLMProvider(ABC):
    """A single synchronous call that sends a request and returns a
    structured response. Providers are responsible for their own
    timeout/retry mechanics at the transport level; app/services/llm/retry.py
    adds a provider-independent bounded-retry wrapper on top for callers
    that want one.
    """

    name: str

    @abstractmethod
    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send `request` and return the provider's response.

        Must raise one of app.services.llm.errors' LLMError subclasses on
        failure (timeout, HTTP/transport error, malformed envelope) — never
        a provider-specific exception type leaking out of this module.
        """
        raise NotImplementedError
