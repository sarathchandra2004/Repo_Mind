"""Ollama provider — local/offline, zero-cost dev target
(docs/TECH_STACK.md). Talks to Ollama's `/api/chat` endpoint directly via
httpx; no SDK.
"""
from __future__ import annotations

import httpx

from app.services.llm.base import LLMProvider
from app.services.llm.errors import LLMConfigurationError, LLMProviderError, LLMTimeoutError
from app.services.llm.types import LLMRequest, LLMResponse, LLMUsage


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, *, base_url: str, timeout_seconds: float) -> None:
        if not base_url:
            raise LLMConfigurationError("Ollama base_url must be set.")
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds

    def complete(self, request: LLMRequest) -> LLMResponse:
        payload = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_output_tokens,
            },
        }
        # Ollama's format="json" only guarantees *valid JSON*, not our
        # schema — schema compliance is still enforced by structured.py.
        if request.json_schema is not None:
            payload["format"] = "json"

        try:
            with httpx.Client(timeout=self._timeout_seconds) as client:
                response = client.post(f"{self._base_url}/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(f"Ollama request timed out after {self._timeout_seconds}s.") from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Could not reach Ollama at {self._base_url}: {exc}") from exc

        if response.status_code != 200:
            raise LLMProviderError(f"Ollama returned HTTP {response.status_code}: {response.text[:500]}")

        try:
            data = response.json()
            text = data["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMProviderError("Ollama returned a malformed response envelope.") from exc

        return LLMResponse(
            text=text,
            usage=LLMUsage(
                input_tokens=data.get("prompt_eval_count"),
                output_tokens=data.get("eval_count"),
            ),
            model=request.model,
            provider=self.name,
            stop_reason=data.get("done_reason"),
        )
