"""Context checks shared by T07 waiters and decisions.

No settled outcome is exposed until the caller matches the pending project,
session, tab, event, nonce, and action digest. The order is intentional: a
stale card or a foreign tab is refused before the stored winner is read.
"""

from __future__ import annotations

from typing import NoReturn

from application.use_cases.resolve_approval_dto import ApprovalPending
from application.use_cases.resolve_approval_types import _ContextPrincipal
from application.use_cases.resolve_approval_values import (
    _DIGEST_FIELDS,
    _EVENT_FIELDS,
    field_text,
    text,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def principal_context(
    principal: object,
    *,
    digest: str = "",
    event_id: str = "",
) -> _ContextPrincipal:
    return _ContextPrincipal(
        project_id=text(getattr(principal, "project_id", None)),
        session_id=text(getattr(principal, "session_id", None)),
        tab_id=text(getattr(principal, "tab_id", None)),
        digest=digest or field_text(principal, _DIGEST_FIELDS),
        event_id=event_id or field_text(principal, _EVENT_FIELDS),
    )


def authorize(
    principal: object,
    pending: ApprovalPending,
    *,
    digest: str = "",
    event_id: str = "",
) -> _ContextPrincipal:
    """Refuse a foreign project, session, tab, event, or action digest."""
    context = principal_context(principal, digest=digest, event_id=event_id)
    _compare(
        context.project_id,
        pending.project_id,
        ErrorCode.INGEST_UNAUTHORIZED,
        ErrorCategory.SECURITY,
        "project",
        "principal cannot resolve approval from another project",
    )
    _compare(
        context.session_id,
        pending.session_id,
        ErrorCode.APPROVAL_NOT_FOUND,
        ErrorCategory.SECURITY,
        "session",
        "approval belongs to another session",
    )
    _compare(
        context.tab_id,
        pending.tab_id,
        ErrorCode.INGEST_TAB_MISMATCH,
        ErrorCategory.SECURITY,
        "tab",
        "approval belongs to another tab",
    )
    if context.event_id and pending.event_id and context.event_id != pending.event_id:
        _raise(
            ErrorCode.INVALID_PARAMS,
            ErrorCategory.SECURITY,
            "approval event context mismatch",
            {"check": "event", "event_id": context.event_id},
        )
    if context.digest and pending.input_sha256 and context.digest != pending.input_sha256:
        _raise(
            ErrorCode.CONFIRM_TOKEN_INVALID,
            ErrorCategory.SECURITY,
            "approval action digest mismatch (stale UI card)",
            {"check": "digest"},
        )
    return context


def require_nonce(expected: str, provided: str) -> None:
    if expected and provided != expected:
        _raise(
            ErrorCode.CONFIRM_TOKEN_INVALID,
            ErrorCategory.SECURITY,
            "Approval nonce mismatch (stale UI card)",
            {"check": "nonce"},
        )


def require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        _raise(
            ErrorCode.INVALID_PARAMS,
            ErrorCategory.VALIDATION,
            f"approval {field} must be a non-empty string",
            {"check": field},
        )
    return value


def _compare(
    provided: str,
    stored: str,
    code: ErrorCode,
    category: ErrorCategory,
    check: str,
    message: str,
) -> None:
    if provided and stored and provided != stored:
        _raise(code, category, message, {"check": check})


def _raise(
    code: ErrorCode,
    category: ErrorCategory,
    message: str,
    details: dict[str, object],
) -> NoReturn:
    raise AconsoleError(
        code=code,
        category=category,
        message=message,
        details=details,
    )


__all__ = ["authorize", "principal_context", "require_nonce", "require_text"]
