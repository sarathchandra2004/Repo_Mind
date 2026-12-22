"""Deterministic stand-in for a real LLMProvider, used by the Phase 3A
semantic-engine test suite. Mirrors fake_git.py's role for
test_git_clone.py: lets tests exercise the real retry/structured-output/
persistence logic without network access or real model non-determinism.

Usage: queue up a script of responses/exceptions and MockLLMProvider
returns/raises them in order, one per `complete()` call.
"""
from __future__ import annotations

from collections.abc import Sequence

from app.services.llm.base import LLMProvider
from app.services.llm.types import LLMRequest, LLMResponse, LLMUsage


class MockLLMProvider(LLMProvider):
    name = "mock"

    def __init__(self, script: Sequence[LLMResponse | Exception]) -> None:
        """`script` is consumed in order, one entry per `complete()` call.
        An entry that's an Exception instance is raised instead of returned.
        Calling `complete()` more times than the script has entries raises
        AssertionError — tests should queue exactly what they expect to be
        consumed.
        """
        self._script = list(script)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if not self._script:
            raise AssertionError("MockLLMProvider.complete() called more times than scripted.")
        next_item = self._script.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item

    @property
    def call_count(self) -> int:
        return len(self.requests)


def make_text_response(text: str, *, model: str = "mock-model", input_tokens: int = 10, output_tokens: int = 10) -> LLMResponse:
    return LLMResponse(
        text=text,
        usage=LLMUsage(input_tokens=input_tokens, output_tokens=output_tokens),
        model=model,
        provider="mock",
    )
