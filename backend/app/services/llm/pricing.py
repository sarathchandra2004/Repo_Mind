"""Best-effort USD cost estimation from token usage.

Returns None whenever pricing for the given model is unknown or usage was
not reported — a fabricated number is worse than an absent one (the same
principle as EvidenceClassification.UNKNOWN: say "don't know" rather than
guess).
"""
from __future__ import annotations

from app.services.llm.types import LLMUsage

# USD per 1,000 tokens as (input_rate, output_rate). Deliberately small
# and explicit — add an entry only for a model actually exercised, rather
# than guessing at pricing for ones that aren't.
_PRICING_PER_1K_TOKENS: dict[str, tuple[float, float]] = {
    "claude-3-5-sonnet-20241022": (0.003, 0.015),
    "claude-3-5-haiku-20241022": (0.0008, 0.004),
}


def estimate_cost_usd(model: str, usage: LLMUsage) -> float | None:
    if usage.input_tokens is None or usage.output_tokens is None:
        return None
    pricing = _PRICING_PER_1K_TOKENS.get(model)
    if pricing is None:
        return None
    input_rate, output_rate = pricing
    return (usage.input_tokens / 1000) * input_rate + (usage.output_tokens / 1000) * output_rate
