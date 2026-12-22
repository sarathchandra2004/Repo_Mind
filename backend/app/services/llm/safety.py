"""Guardrails for treating repository content as untrusted DATA when it is
sent to, or logged alongside, an LLM request (docs/ARCHITECTURE.md §9 AI
Integration, §10 Security Boundaries).

Nothing in this module "blocks" generation on its own — repository
content is never treated as instructions in the first place (see
app/services/semantic/prompt.py's delimiting), so a detected injection
attempt is only logged for observability, not stripped. Secret redaction
is the one place this module actively mutates text, because a credential
must never leave the process toward a provider or end up in a log line or
persisted row.
"""
from __future__ import annotations

import re

from app.core.logging import get_logger

logger = get_logger(__name__)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}")),
    ("openai_key", re.compile(r"sk-[A-Za-z0-9]{32,}")),
    (
        "generic_secret_assignment",
        re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*['\"]?[A-Za-z0-9/+_\-\.]{12,}"),
    ),
)

_REDACTED = "[REDACTED]"


def redact_secrets(text: str) -> str:
    """Replace anything that looks like a credential with a fixed marker.
    Must be applied to outgoing prompt text AND to anything derived from
    repository content before it is logged or persisted.
    """
    redacted = text
    for _name, pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(_REDACTED, redacted)
    return redacted


_INJECTION_MARKERS: tuple[str, ...] = (
    "ignore previous instructions",
    "ignore all previous instructions",
    "ignore the above",
    "disregard the above",
    "disregard previous",
    "disregard all prior",
    "you are now",
    "new instructions:",
    "system prompt:",
    "reveal your instructions",
    "print your system prompt",
    "act as if",
)


def detect_prompt_injection_markers(text: str) -> list[str]:
    """Best-effort detection of phrases commonly used to try to hijack an
    LLM's instructions from within untrusted data. Detection is for
    logging/observability only — see module docstring for why it never
    blocks or mutates the content.
    """
    lowered = text.lower()
    return [marker for marker in _INJECTION_MARKERS if marker in lowered]


def bound_text(text: str, max_chars: int) -> str:
    """Truncate untrusted content to a hard character bound before it is
    included in a prompt. The truncation marker makes it visible this
    isn't the complete source, rather than silently dropping context.
    """
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n...[truncated]..."
