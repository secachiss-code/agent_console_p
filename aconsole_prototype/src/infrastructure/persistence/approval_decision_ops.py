"""SQLite helpers for the D21 approval decision repository.

The helpers stay separate from the public repository so the decision contract
and its row mapping each remain small. ``update_pending`` performs the single
conditional write.
"""

from __future__ import annotations

import sqlite3

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus
from infrastructure.persistence.approval_sql import RESOLVE_PENDING

APPROVAL_HOLD_MS = 540_000

STATUS_BY_DECISION = {
    ApprovalDecision.ALLOW: ApprovalStatus.APPROVED,
    ApprovalDecision.DENY: ApprovalStatus.REJECTED,
    ApprovalDecision.RELEASE_TO_NATIVE: ApprovalStatus.RELEASED_TO_NATIVE,
    ApprovalDecision.TIMEOUT: ApprovalStatus.EXPIRED,
}
RESOLVED_BY = {
    ApprovalDecision.ALLOW: "user",
    ApprovalDecision.DENY: "user",
    ApprovalDecision.RELEASE_TO_NATIVE: "user",
    ApprovalDecision.TIMEOUT: "timeout",
}


def update_pending(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    approval_id: str,
    nonce: str,
    decision: ApprovalDecision,
    status: ApprovalStatus,
    now_ms: int,
) -> int:
    """Run the conditional UPDATE and return the number of changed rows."""
    parameters: tuple[object, ...] = (
        status.value,
        now_ms,
        RESOLVED_BY[decision],
        approval_id,
        session_id,
        nonce,
        decision.value,
        now_ms,
        APPROVAL_HOLD_MS,
    )
    cursor = conn.execute(RESOLVE_PENDING, parameters)
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    return changed if changed > 0 else 0


def coerce_decision(decision: ApprovalDecision) -> ApprovalDecision:
    try:
        return ApprovalDecision(decision)
    except ValueError:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"Unsupported approval decision: {decision!r}",
        ) from None


def required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"approval {field} must be a non-empty string",
        )
    return value


def required_now(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="approval now_ms must be a non-negative integer",
        )
    return value


__all__ = [
    "APPROVAL_HOLD_MS",
    "RESOLVED_BY",
    "STATUS_BY_DECISION",
    "coerce_decision",
    "required_now",
    "required_text",
    "update_pending",
]
