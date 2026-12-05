"""Decode one bounded hook body into a typed event.

The caller has already confirmed Origin, token, project, and tab. This module
enforces the body limit, decodes one JSON object, binds it to the trusted
project/tab, and selects a stable provider event id. Only then does it build
the D16 usage fact, the approval fact, and the StreamItem. Any refusal is an
``AconsoleError`` raised before the writer is called.
"""

from __future__ import annotations

from typing import NoReturn

import msgspec

from contracts.stream_dto import StreamItem
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.hook_ingest_approval_payload import approval_from
from presentation.transport.hook_ingest_canonical import canonical_json
from presentation.transport.hook_ingest_dto import DecodedHookEvent, digest_for
from presentation.transport.hook_ingest_usage_payload import usage_from
from presentation.transport.hook_ingest_values import as_object, first, first_text, text

_ID_KEYS = (
    "provider_event_id",
    "upstream_event_id",
    "source_event_id",
    "source_cursor",
    "turn_id",
    "event_id",
    "requestID",
    "id",
)
_NESTED_KEYS = ("payload", "data", "event")
_PROVIDER_KEYS = ("provider", "provider_id", "agent_kind", "agent")


def decode_hook(
    body: object,
    *,
    limit: int,
    expected_project: str,
    expected_tab: str,
    provider: str = "",
) -> DecodedHookEvent:
    """Return the typed event or raise ``INGEST_PAYLOAD_INVALID``."""
    raw = _body_bytes(body, limit)
    try:
        decoded: object = msgspec.json.decode(raw)  # pyright: ignore[reportAny]
    except (msgspec.DecodeError, UnicodeDecodeError, ValueError) as error:
        raise _invalid("Hook body is not valid JSON", "body") from error
    if not isinstance(decoded, dict):
        _invalid("Hook body must be one JSON object", "body")
    root = as_object(decoded, "body")  # pyright: ignore[reportUnknownArgumentType]
    if not root:
        _invalid("Hook body must not be empty", "body")
    _bind_project(root, expected_project)
    _bind_tab(root, expected_tab)
    try:
        body_json = canonical_json(root)
    except (TypeError, ValueError) as error:
        raise _invalid("Hook body is not valid JSON", "body") from error
    digest = digest_for(body_json)
    event_type = first_text(root, ("event_type", "hook_event_name", "type")) or "hook"
    provider_name = _provider(root, provider)
    provider_event_id = _provider_event_id(root) or f"body-{digest[:32]}"
    return DecodedHookEvent(
        project_id=expected_project,
        tab_id=expected_tab,
        provider=provider_name,
        event_type=event_type,
        provider_event_id=provider_event_id,
        digest=digest,
        body_json=body_json,
        payload=root,
        stream_item=StreamItem(
            tab_id=expected_tab,
            source=provider_name,
            kind=first_text(root, ("kind", "stream_kind")) or "hook",
            payload_json=body_json,
        ),
        usage=usage_from(
            root,
            project_id=expected_project,
            tab_id=expected_tab,
            provider=provider_name,
            provider_event_id=provider_event_id,
        ),
        approval=approval_from(
            root,
            provider_event_id=provider_event_id,
            event_type=event_type,
        ),
    )


def _body_bytes(body: object, limit: int) -> bytes:
    if isinstance(body, str):
        raw = body.encode("utf-8")
    elif isinstance(body, bytes):
        raw = body
    elif isinstance(body, bytearray):
        raw = bytes(body)
    elif isinstance(body, memoryview):
        raw = body.tobytes()
    else:
        _invalid("Hook body must be bytes or text", "body")
    if not raw:
        _invalid("Hook body must not be empty", "body")
    if len(raw) > limit:
        _invalid(f"Hook body exceeds {limit} bytes", "body")
    return raw


def _bind_project(root: dict[str, object], expected: str) -> None:
    found = first(root, ("project_id", "project"))
    if found is None:
        return
    claimed = text(found, "project_id")
    if not claimed:
        _invalid("Hook project id must not be empty", "project_id")
    if claimed != expected:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"Hook project '{claimed}' is outside confirmed project '{expected}'",
            hint="Send a hook whose project belongs to the confirmed session",
            details={"check": "project", "project_id": claimed},
        )


def _bind_tab(root: dict[str, object], expected: str) -> None:
    found = first(root, ("tab_id", "tabId"))
    if found is None:
        return
    claimed = text(found, "tab_id")
    if not claimed:
        _invalid("Hook tab id must not be empty", "tab_id")
    if claimed != expected:
        raise AconsoleError(
            code=ErrorCode.INGEST_TAB_MISMATCH,
            category=ErrorCategory.SECURITY,
            message=f"Hook tab '{claimed}' is not the authenticated tab '{expected}'",
            hint="Send the hook from the tab that owns the confirmed session",
            details={"check": "tab", "tab_id": claimed},
        )


def _provider(root: dict[str, object], fallback: str) -> str:
    for values in _views(root):
        name = first_text(values, _PROVIDER_KEYS)
        if name:
            return name
    return fallback or "hook"


def _provider_event_id(root: dict[str, object]) -> str:
    for values in _views(root):
        for name in _ID_KEYS:
            found = values.get(name)
            if found is None:
                continue
            candidate = text(found, name)
            if candidate:
                return candidate
    return ""


def _views(root: dict[str, object]) -> tuple[dict[str, object], ...]:
    views: list[dict[str, object]] = [root]
    for key in _NESTED_KEYS:
        nested = root.get(key)
        if isinstance(nested, dict):
            views.append(as_object(nested, key))  # pyright: ignore[reportUnknownArgumentType]
    return tuple(views)


def _invalid(message: str, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INGEST_PAYLOAD_INVALID,
        category=ErrorCategory.VALIDATION,
        message=message,
        hint="Send one bounded JSON object with a stable provider event id",
        details={"check": "payload", "field": field},
    )


__all__ = ["decode_hook"]
