"""Provider-independent request/response types for the LLM gateway.

These dataclasses are the only shape callers and providers agree on — no
provider (Ollama, Claude, ...) leaks its own wire format past its own
module. See docs/TECH_STACK.md's `LLMClient.complete()` /
`complete_structured()` design.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LLMMessage:
    role: str  # "system" | "user"
    content: str


@dataclass(frozen=True)
class LLMRequest:
    messages: tuple[LLMMessage, ...]
    model: str
    max_output_tokens: int
    temperature: float = 0.0
    json_schema: dict | None = None
    """When set, providers that natively support structured/JSON output
    should use it. Providers that don't must fall back to prompt-based
    instructions. Either way this does NOT guarantee the response matches
    the schema — callers must still validate it (see structured.py).
    """


@dataclass(frozen=True)
class LLMUsage:
    input_tokens: int | None
    output_tokens: int | None
    """`None` when the provider doesn't report usage for a given call.
    Never fabricate a number the provider didn't actually supply.
    """


@dataclass(frozen=True)
class LLMResponse:
    text: str
    usage: LLMUsage
    model: str
    provider: str
    stop_reason: str | None = None
