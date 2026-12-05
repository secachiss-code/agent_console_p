"""Map a D21 decision result (or a small test double) to ``ApprovalResult``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from application.use_cases.resolve_approval_dto import (
    ApprovalPending,
    ApprovalResult,
    decision_for_status,
)
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus

_STATUS_BY_DECISION = {
    ApprovalDecision.ALLOW: ApprovalStatus.APPROVED,
    ApprovalDecision.DENY: ApprovalStatus.REJECTED,
    ApprovalDecision.RELEASE_TO_NATIVE: ApprovalStatus.RELEASED_TO_NATIVE,
    ApprovalDecision.TIMEOUT: ApprovalStatus.EXPIRED,
}


def result_from_writer(
    value: object,
    *,
    pending: ApprovalPending,
    choice: ApprovalDecision,
    now_ms: int,
) -> ApprovalResult:
    if isinstance(value, ApprovalResult):
        return _with_context(value, pending)
    if value is None:
        status = _STATUS_BY_DECISION[choice]
        return ApprovalResult(
            approval_id=pending.approval_id,
            status=status,
            decision=choice,
            applied=True,
            native_fallback=status
            in {
                ApprovalStatus.EXPIRED,
                ApprovalStatus.RELEASED_TO_NATIVE,
            }
            and pending.fallback_to_native,
            resolved_at_epoch_ms=now_ms,
            project_id=pending.project_id,
            session_id=pending.session_id,
            tab_id=pending.tab_id,
            event_id=pending.event_id,
            nonce=pending.nonce,
            input_sha256=pending.input_sha256,
        )
    outcome = _outcome_text(_get(value, "outcome"))
    status = _status(_get(value, "status"))
    applied = _bool(_get(value, "applied"))
    existing = _bool(_get(value, "existing"))
    expired = _bool(_get(value, "expired")) or outcome == "expired"
    if value is True or value == 1:
        applied = True
    elif value is False or value == 0:
        existing = True
    if status is None:
        status = _STATUS_BY_DECISION[choice]
    if outcome == "applied":
        applied = True
    if outcome == "existing":
        existing = True
    if not applied and not existing and not expired and status is not ApprovalStatus.PENDING:
        existing = True
    decision = _decision(_get(value, "decision")) or decision_for_status(status)
    resolved = _get(value, "resolved_at_epoch_ms")
    resolved_at = resolved if isinstance(resolved, int) and not isinstance(resolved, bool) else None
    native = status in {ApprovalStatus.EXPIRED, ApprovalStatus.RELEASED_TO_NATIVE}
    return ApprovalResult(
        approval_id=pending.approval_id,
        status=status,
        decision=decision or (None if status is ApprovalStatus.PENDING else choice),
        applied=applied,
        existing=existing,
        expired_outcome=expired,
        native_fallback=native and pending.fallback_to_native,
        resolved_at_epoch_ms=resolved_at,
        project_id=pending.project_id,
        session_id=pending.session_id,
        tab_id=pending.tab_id,
        event_id=pending.event_id,
        nonce=pending.nonce,
        input_sha256=pending.input_sha256,
        reason=outcome or None,
    )


def _get(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        return value.get(name)  # pyright: ignore[reportUnknownMemberType]
    return getattr(value, name, None)


def _with_context(result: ApprovalResult, pending: ApprovalPending) -> ApprovalResult:
    return replace(
        result,
        approval_id=result.approval_id or pending.approval_id,
        project_id=result.project_id or pending.project_id,
        session_id=result.session_id or pending.session_id,
        tab_id=result.tab_id or pending.tab_id,
        event_id=result.event_id or pending.event_id,
        nonce=result.nonce or pending.nonce,
        input_sha256=result.input_sha256 or pending.input_sha256,
    )


def _status(value: object) -> ApprovalStatus | None:
    if isinstance(value, ApprovalStatus):
        return value
    if isinstance(value, str):
        try:
            return ApprovalStatus(value)
        except ValueError:
            return None
    return None


def _decision(value: object) -> ApprovalDecision | None:
    if isinstance(value, ApprovalDecision):
        return value
    if isinstance(value, str):
        try:
            return ApprovalDecision(value)
        except ValueError:
            return None
    return None


def _outcome_text(value: object) -> str | None:
    if isinstance(value, str):
        return value
    raw = getattr(value, "value", None)
    return raw if isinstance(raw, str) else None


def _bool(value: object) -> bool:
    return value if isinstance(value, bool) else False


__all__ = ["result_from_writer"]
