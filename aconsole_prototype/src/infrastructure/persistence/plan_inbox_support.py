"""Stable keys, row decoding, and refusals for the H22 plan inbox writer."""

from __future__ import annotations

import hashlib
import sqlite3
from typing import NoReturn

from application.use_cases.escalate_node_dto import InboxItem
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import (
    AttemptStatus,
    EscalationReason,
    NodeStatus,
)

_INBOX_KINDS = frozenset(
    ("escalation", "attempts_exhausted", "scope_request", "review_needed"),
)

_REASON_KINDS = {
    "attempts": "attempts_exhausted",
    "attempt": "attempts_exhausted",
    "replan": "escalation",
    "human": "escalation",
    "scope": "scope_request",
    "review": "review_needed",
}


def inbox_id(
    project_id: str,
    node_id: str,
    attempt_id: str,
    reason: str,
) -> str:
    """Hash the normalized node/attempt/reason triple into one stable key."""
    payload: list[JsonValue] = [project_id, node_id, attempt_id, reason]
    digest = hashlib.sha256(JsonSerializer.dumps(payload).encode("utf-8")).hexdigest()
    return f"inb_{digest[:32]}"


def inbox_kind(reason: str) -> str:
    """Map a reason to one of the four schema-approved inbox kinds."""
    normalized = _REASON_KINDS.get(reason, reason)
    return normalized if normalized in _INBOX_KINDS else "escalation"


def reason_text(reason: EscalationReason | str) -> str:
    """Return the canonical reason value, preserving unknown free-form text."""
    if isinstance(reason, EscalationReason):
        return reason.value
    if not reason or "\x00" in reason:
        bad_reason()
    try:
        return EscalationReason(reason).value
    except ValueError:
        pass
    try:
        return EscalationReason(reason.casefold()).value
    except ValueError:
        return reason


def decode_item(
    row: tuple[object, ...],
    *,
    attempt_id: str,
    reason: EscalationReason | str,
    node_status: NodeStatus,
    attempt_status: AttemptStatus,
    node_key: str,
    attempt_no: int,
    replayed: bool,
) -> InboxItem:
    """Build the public item from one stored or freshly written inbox row."""
    if len(row) != 7:
        raise sqlite3.IntegrityError("plan_inbox row has an unexpected shape")
    return InboxItem(
        inbox_id=required_text(row[0], "inbox_id"),
        plan_id=required_text(row[1], "plan_id"),
        node_id=required_text(row[2], "node_id"),
        attempt_id=attempt_id,
        kind=required_text(row[3], "kind"),
        message=required_text(row[4], "message"),
        reason=reason,
        node_status=node_status,
        attempt_status=attempt_status,
        resolved=boolean(row[5]),
        created_at_epoch_ms=integer(row[6], "created_at_epoch_ms"),
        node_key=node_key,
        attempt_no=attempt_no,
        replayed=replayed,
    )


def node_status(value: object) -> NodeStatus:
    """Parse one stored node status or reject a corrupt row."""
    if not isinstance(value, str):
        raise sqlite3.IntegrityError("plan_nodes.status must be text")
    try:
        return NodeStatus(value)
    except ValueError:
        raise sqlite3.IntegrityError("plan_nodes.status is not a known status") from None


def attempt_status(value: object) -> AttemptStatus:
    """Parse one stored attempt status or reject a corrupt row."""
    if not isinstance(value, str):
        raise sqlite3.IntegrityError("node_attempts.status must be text")
    try:
        return AttemptStatus(value)
    except ValueError:
        raise sqlite3.IntegrityError("node_attempts.status is not a known status") from None


def required_text(value: object, field: str) -> str:
    """Read one stored non-empty identifier."""
    if not isinstance(value, str) or not value:
        raise sqlite3.IntegrityError(f"{field} must be non-empty text")
    return value


def integer(value: object, field: str) -> int:
    """Read one stored integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise sqlite3.IntegrityError(f"{field} must be an integer")
    return value


def boolean(value: object) -> bool:
    """Read one stored SQLite boolean."""
    if value not in (0, 1):
        raise sqlite3.IntegrityError("plan_inbox.resolved must be 0 or 1")
    return value == 1


def missing_node(node_id: str) -> NoReturn:
    """Refuse a node that is not inside this project."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"plan node '{node_id}' was not found in this project",
        details={"check": "node_scope", "node_id": node_id},
    )


def missing_attempt(attempt_id: str) -> NoReturn:
    """Refuse an attempt id that has no stored row."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"attempt '{attempt_id}' was not found",
        details={"check": "attempt_id", "attempt_id": attempt_id},
    )


def attempt_scope(node_id: str, attempt_id: str) -> NoReturn:
    """Refuse an attempt that belongs to another node."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"attempt '{attempt_id}' does not belong to node '{node_id}'",
        details={
            "check": "attempt_scope",
            "node_id": node_id,
            "attempt_id": attempt_id,
        },
    )


def bad_reason() -> NoReturn:
    """Refuse a missing, empty, or NUL-containing reason."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="reason must be a non-empty string",
        details={"check": "reason"},
    )


__all__ = [
    "attempt_scope",
    "attempt_status",
    "bad_reason",
    "boolean",
    "decode_item",
    "inbox_id",
    "inbox_kind",
    "integer",
    "missing_attempt",
    "missing_node",
    "node_status",
    "reason_text",
    "required_text",
]
