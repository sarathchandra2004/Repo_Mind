"""Claude provider — first hosted provider (docs/TECH_STACK.md). Talks to
the Anthropic Messages API directly via httpx; no `anthropic` SDK, no
LangChain.
"""
from __future__ import annotations

import httpx

from app.services.llm.base import LLMProvider
from app.services.llm.errors import LLMConfigurationError, LLMProviderError, LLMTimeoutError
from app.services.llm.types import LLMRequest, LLMResponse, LLMUsage


class ClaudeProvider(LLMProvider):
    name = "claude"

    def __init__(
        self, *, api_key: str | None, base_url: str, api_version: str, timeout_seconds: float
    ) -> None:
        if not api_key:
            raise LLMConfigurationError(
                "REPOMIND_ANTHROPIC_API_KEY must be set to use the claude provider."
            )
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._api_version = api_version
        self._timeout_seconds = timeout_seconds

    def complete(self, request: LLMRequest) -> LLMResponse:
        # Anthropic's Messages API takes `system` as a separate top-level
        # field, not a message with role="system".
        system_parts = [m.content for m in request.messages if m.role == "system"]
        turn_messages = [
            {"role": m.role, "content": m.content} for m in request.messages if m.role != "system"
        ]

        payload = {
            "model": request.model,
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
            "messages": turn_messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)

        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": self._api_version,
            "content-type": "application/json",
        }

        try:
            with httpx.Client(timeout=self._timeout_seconds) as client:
                response = client.post(f"{self._base_url}/v1/messages", json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(f"Claude request timed out after {self._timeout_seconds}s.") from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Could not reach Claude API: {exc}") from exc

        if response.status_code != 200:
            raise LLMProviderError(f"Claude API returned HTTP {response.status_code}: {response.text[:500]}")

        try:
            data = response.json()
            content_blocks = data["content"]
            text = "".join(block.get("text", "") for block in content_blocks if block.get("type") == "text")
            usage = data.get("usage") or {}
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMProviderError("Claude API returned a malformed response envelope.") from exc

        return LLMResponse(
            text=text,
            usage=LLMUsage(
                input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"),
            ),
            model=request.model,
            provider=self.name,
            stop_reason=data.get("stop_reason"),
        )
