"""Value coercion and clock helpers for T07."""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import datetime

from application.use_cases.resolve_approval_dto import APPROVAL_HOLD_MS, ApprovalPending
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision

_DIGEST_FIELDS = ("digest", "input_sha256", "action_digest", "payload_digest")
_EVENT_FIELDS = ("event_id", "provider_event_id", "upstream_event_id")


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def field_text(source: object, names: tuple[str, ...]) -> str:
    for name in names:
        found = text(getattr(source, name, None))
        if found:
            return found
    return ""


def coerce_choice(value: object) -> ApprovalDecision:
    if isinstance(value, ApprovalDecision):
        return value
    if isinstance(value, Mapping):
        for key in ("decision", "choice", "behavior", "response"):
            found = value.get(key)  # pyright: ignore[reportUnknownMemberType]
            if found is not None:
                return coerce_choice(found)
    if isinstance(value, str):
        try:
            return ApprovalDecision(value)
        except ValueError:
            pass
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"Unsupported approval decision: {value!r}",
        details={"check": "decision"},
    )


def clock_now_ms(clock: object | None) -> int:
    if clock is None:
        return time.time_ns() // 1_000_000
    method = getattr(clock, "now_ms", None)
    if callable(method):
        return _as_ms(method())
    method = getattr(clock, "epoch_ms", None)
    if callable(method):
        return _as_ms(method())
    method = getattr(clock, "now", None)
    if callable(method):
        return _as_ms(method())
    if callable(clock):
        return _as_ms(clock())
    raise TypeError("clock must expose now_ms(), epoch_ms(), now(), or be callable")


def _as_ms(value: object) -> int:
    if isinstance(value, datetime):
        return int(value.timestamp() * 1000)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        return int(value * 1000) if value < 1_000_000_000_000 else int(value)
    raise TypeError("clock must return epoch milliseconds or a datetime")


def pending_from(value: object, *, hold_ms: int = APPROVAL_HOLD_MS) -> ApprovalPending:
    """Accept an ``ApprovalPending`` or a hook-shaped object."""
    if isinstance(value, ApprovalPending):
        return value
    approval_id = field_text(value, ("approval_id", "id", "request_id", "requestID"))
    nonce = field_text(value, ("nonce",))
    created = _created_ms(value)
    expires = _expires_ms(value)
    hold = hold_ms if expires is None else max(0, expires - created)
    return ApprovalPending(
        approval_id=approval_id,
        nonce=nonce,
        project_id=field_text(value, ("project_id",)),
        session_id=field_text(value, ("session_id",)),
        tab_id=field_text(value, ("tab_id",)),
        event_id=field_text(value, _EVENT_FIELDS) or approval_id,
        input_sha256=field_text(value, _DIGEST_FIELDS),
        created_at_epoch_ms=created,
        hold_ms=hold,
        fallback_to_native=bool(getattr(value, "fallback_to_native", True)),
    )


def _created_ms(source: object) -> int:
    found = getattr(source, "created_at_epoch_ms", None)
    if isinstance(found, int) and not isinstance(found, bool):
        return found
    at = getattr(source, "at", None)
    if isinstance(at, datetime):
        return int(at.timestamp() * 1000)
    requested = getattr(source, "requested_at", None)
    if isinstance(requested, datetime):
        return int(requested.timestamp() * 1000)
    return 0


def _expires_ms(source: object) -> int | None:
    found = getattr(source, "expires_at_epoch_ms", None)
    if isinstance(found, int) and not isinstance(found, bool):
        return found
    at = getattr(source, "expires_at", None)
    if isinstance(at, datetime):
        return int(at.timestamp() * 1000)
    return None


__all__ = [
    "_DIGEST_FIELDS",
    "_EVENT_FIELDS",
    "clock_now_ms",
    "coerce_choice",
    "field_text",
    "pending_from",
    "text",
]
