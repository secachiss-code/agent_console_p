"""Small checks and result transitions shared by the T07 mixins."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime

from application.use_cases.resolve_approval_context import (
    authorize,
    require_nonce,
    require_text,
)
from application.use_cases.resolve_approval_dto import (
    ApprovalPending,
    ApprovalResult,
)
from application.use_cases.resolve_approval_types import _ContextPrincipal, _Entry
from application.use_cases.resolve_approval_values import clock_now_ms, field_text
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus


def approval_id_of(principal: object, approval_id: str | None) -> str:
    if approval_id is not None:
        return require_text(approval_id, "approval_id")
    if isinstance(principal, str):
        return require_text(principal, "approval_id")
    return require_text(
        field_text(principal, ("approval_id", "request_id", "requestID")),
        "approval_id",
    )


def authorize_entry(
    entry: _Entry,
    principal: object,
    nonce: str | None,
    digest: str = "",
    event_id: str = "",
) -> None:
    card = entry.pending
    require_nonce(card.nonce, "" if nonce is None else nonce)
    _ = authorize(principal, card, digest=digest, event_id=event_id)


def authorize_result(
    result: ApprovalResult,
    principal: object,
    nonce: str | None,
    digest: str = "",
    event_id: str = "",
) -> None:
    card = ApprovalPending(
        approval_id=result.approval_id,
        nonce=result.nonce,
        project_id=result.project_id,
        session_id=result.session_id,
        tab_id=result.tab_id,
        event_id=result.event_id,
        input_sha256=result.input_sha256,
    )
    authorize_entry(_Entry(card), principal, nonce, digest, event_id)


def principal_of(value: object) -> object:
    if isinstance(value, _ContextPrincipal):
        return value
    if hasattr(value, "project_id"):
        return value
    return _ContextPrincipal()


def same_card(stored: ApprovalPending, offered: ApprovalPending) -> None:
    if (
        stored.nonce != offered.nonce
        or stored.session_id != offered.session_id
        or stored.tab_id != offered.tab_id
        or stored.event_id != offered.event_id
        or stored.input_sha256 != offered.input_sha256
    ):
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.SECURITY,
            message="approval context differs from the pending card",
            details={"check": "context"},
        )


def actual_choice(
    pending: ApprovalPending,
    choice: ApprovalDecision,
    now_ms: int,
) -> ApprovalDecision:
    if choice is not ApprovalDecision.TIMEOUT and pending.is_expired_at(now_ms):
        return ApprovalDecision.TIMEOUT
    return choice


def expired_result(
    pending: ApprovalPending,
    result: ApprovalResult,
    now_ms: int,
) -> ApprovalResult:
    return replace(
        result,
        status=ApprovalStatus.EXPIRED,
        decision=ApprovalDecision.TIMEOUT,
        applied=True,
        existing=False,
        expired_outcome=True,
        native_fallback=pending.fallback_to_native,
        resolved_at_epoch_ms=result.resolved_at_epoch_ms or now_ms,
        reason=result.reason or "timeout",
    )


def not_found(approval_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.APPROVAL_NOT_FOUND,
        category=ErrorCategory.SECURITY,
        message=f"Approval '{approval_id}' was not found",
    )


def optional_now(
    now_ms: int | None,
    at: datetime | int | None,
    clock: object | None,
) -> int:
    if now_ms is not None:
        return now_ms
    if isinstance(at, datetime):
        return int(at.timestamp() * 1000)
    if isinstance(at, int) and not isinstance(at, bool):
        return at
    return clock_now_ms(clock)


def running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def failed_result(reason: str) -> ApprovalResult:
    return ApprovalResult(
        approval_id="",
        status=ApprovalStatus.PENDING,
        native_fallback=True,
        reason=reason,
    )


__all__ = [
    "actual_choice",
    "approval_id_of",
    "authorize_entry",
    "authorize_result",
    "expired_result",
    "failed_result",
    "not_found",
    "optional_now",
    "principal_of",
    "running_loop",
    "same_card",
]
