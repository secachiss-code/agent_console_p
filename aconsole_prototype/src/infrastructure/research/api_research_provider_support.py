"""Decode and bound a K08 provider response.

The support module keeps the JSON shape checks out of the adapter class. It
accepts the common result keys used by research APIs, validates citations, and
never returns a complete outcome for an empty or malformed body.
"""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.research.api_research_provider_dto import (
    ProviderOutcome,
    ProviderSource,
    ResearchAnswer,
)
from infrastructure.research.api_research_provider_http_dto import HttpResponse

_ANSWER_KEYS = ("body", "markdown", "answer", "content", "text", "result")
_PROVIDER_KEYS = ("provider_id", "provider", "model", "engine")
_REQUEST_KEYS = ("request_id", "id", "response_id")
_MAX_BODY_BYTES = 1024 * 1024


def decode_result(response: HttpResponse, *, attempts: int = 1) -> ProviderOutcome:
    """Validate one 2xx body and return a complete outcome or invalid result."""
    text = response.text.strip()
    if not text or len(text.encode("utf-8")) > _MAX_BODY_BYTES:
        return invalid(attempts)
    try:
        raw = JsonSerializer.loads(text)
    except AconsoleError:
        return invalid(attempts)
    answer = _answer(raw)
    if answer is None:
        return invalid(attempts)
    return ProviderOutcome.complete(answer, attempts=attempts)


def invalid(attempts: int) -> ProviderOutcome:
    """Return the bounded non-retryable decode failure for a bad 2xx body."""
    return ProviderOutcome.retryable_failure(
        "provider_invalid_response",
        "provider 2xx response is not a valid research result",
        attempts=attempts,
    )


def expired(attempts: int) -> ProviderOutcome:
    """Return the retryable failure used when the deadline has already passed."""
    return ProviderOutcome.retryable_failure(
        "deadline_exceeded",
        "provider deadline has already expired",
        attempts=attempts,
    )


def _answer(raw: JsonValue) -> ResearchAnswer | None:
    if isinstance(raw, str):
        return ResearchAnswer(body=raw) if raw.strip() else None
    if not isinstance(raw, dict):
        return None
    body = _first_text(raw, _ANSWER_KEYS)
    if body is None and isinstance(raw.get("result"), dict):
        return _answer(raw["result"])
    if body is None or not body.strip():
        return None
    sources = _sources(raw.get("sources"))
    if sources is None:
        return None
    return ResearchAnswer(
        body=body,
        sources=sources,
        provider_id=_first_text(raw, _PROVIDER_KEYS) or "",
        request_id=_first_text(raw, _REQUEST_KEYS) or "",
    )


def _sources(value: JsonValue) -> tuple[ProviderSource, ...] | None:
    if value is None:
        return ()
    if not isinstance(value, list):
        return None
    parsed: list[ProviderSource] = []
    for item in value:
        if isinstance(item, str) and item:
            parsed.append(ProviderSource(item))
            continue
        if not isinstance(item, dict):
            return None
        url = _first_text(item, ("url", "href", "link"))
        if url is None:
            return None
        parsed.append(ProviderSource(url, _first_text(item, ("title", "name")) or ""))
    return tuple(parsed)


def _first_text(payload: dict[str, JsonValue], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


__all__ = ["decode_result", "expired", "invalid"]
