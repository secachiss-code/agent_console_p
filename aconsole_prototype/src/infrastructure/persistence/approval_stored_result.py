"""Classify the stored approval row after a zero-row conditional update.

The read happens in the same transaction as the losing UPDATE. Identity is
checked before the stored decision is exposed, so a stale nonce or another
session is refused without leaking the winner's outcome.
"""

from __future__ import annotations

import sqlite3
from typing import TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalStatus
from infrastructure.persistence.approval_decision_ops import APPROVAL_HOLD_MS
from infrastructure.persistence.approval_result_dto import (
    DecisionOutcome,
    DecisionResult,
)
from infrastructure.persistence.approval_sql import SELECT_APPROVAL


def stored_result(
    conn: sqlite3.Connection,
    session_id: str,
    approval_id: str,
    nonce: str,
    now_ms: int,
) -> DecisionResult:
    """Read and classify the row after the conditional UPDATE matched none."""
    row = _one(conn, SELECT_APPROVAL, (approval_id,))
    if row is None:
        raise _not_found(approval_id)
    stored_id = _text(row[0], "approval_id")
    stored_session = _text(row[1], "session_id")
    stored_nonce = _text(row[2], "nonce")
    stored_status = _status(row[3])
    created_at = _int(row[4], "created_at_epoch_ms")
    resolved_at = _optional_int(row[5], "resolved_at_epoch_ms")
    if stored_id != approval_id or stored_session != session_id:
        raise _not_found(approval_id)
    if stored_nonce != nonce:
        raise _nonce_invalid()
    if stored_status is not ApprovalStatus.PENDING:
        return DecisionResult(
            approval_id=approval_id,
            outcome=DecisionOutcome.EXISTING,
            status=stored_status,
            resolved_at_epoch_ms=resolved_at,
        )
    deadline = created_at + APPROVAL_HOLD_MS
    outcome = DecisionOutcome.EXPIRED if now_ms >= deadline else DecisionOutcome.EXISTING
    return DecisionResult(
        approval_id=approval_id,
        outcome=outcome,
        status=stored_status,
        resolved_at_epoch_ms=resolved_at,
    )


def _one(
    conn: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...] | None:
    cursor = conn.execute(sql, parameters)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not _is_row(raw):
        raise sqlite3.IntegrityError("approvals row is not a tuple")
    return raw


def _text(value: object, column: str) -> str:
    if not isinstance(value, str):
        raise sqlite3.IntegrityError(f"approvals.{column} must be text")
    return value


def _int(value: object, column: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise sqlite3.IntegrityError(f"approvals.{column} must be an integer")
    return value


def _optional_int(value: object, column: str) -> int | None:
    if value is None:
        return None
    return _int(value, column)


def _status(value: object) -> ApprovalStatus:
    if not isinstance(value, str):
        raise sqlite3.IntegrityError("approvals.status must be text")
    try:
        return ApprovalStatus(value)
    except ValueError:
        raise sqlite3.IntegrityError(f"approvals.status has unknown value {value!r}") from None


def _not_found(approval_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.APPROVAL_NOT_FOUND,
        category=ErrorCategory.SECURITY,
        message=f"Approval '{approval_id}' was not found for this session",
    )


def _nonce_invalid() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.CONFIRM_TOKEN_INVALID,
        category=ErrorCategory.SECURITY,
        message="Approval nonce mismatch (stale UI card)",
    )


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = ["stored_result"]
