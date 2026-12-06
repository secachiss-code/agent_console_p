"""Write one idempotent H22 escalation into ``plan_inbox``.

The writer resolves the node inside the project and verifies that the attempt
belongs to that node before an inbox row is written. The inbox primary key is a
deterministic digest of ``(project, node, attempt, reason)``, so two identical
signals - including two competing writers - address the same row. The insert
uses ``ON CONFLICT DO NOTHING`` and then reads the stored row; a repeated call
returns that row with ``replayed=True``.

No ``plan_nodes`` or ``node_attempts`` column is updated. Escalation only asks
the operator to decide, so H06 acceptCommit and H07 replaceNode keep the exact
state that was escalated.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.escalate_node_dto import InboxItem
from domain.enums.domain_enums import (
    AttemptStatus,
    EscalationReason,
    NodeStatus,
)
from infrastructure.persistence.plan_inbox_sql import (
    INSERT_INBOX,
    SELECT_ATTEMPT,
    SELECT_INBOX,
    SELECT_NODE,
)
from infrastructure.persistence.plan_inbox_support import (
    attempt_scope,
    attempt_status,
    decode_item,
    inbox_id,
    inbox_kind,
    integer,
    missing_attempt,
    missing_node,
    node_status,
    reason_text,
    required_text,
)
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_validation import now_ms


def add_plan_inbox_once(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    attempt_id: str,
    reason: EscalationReason | str,
) -> InboxItem:
    """Store one stable inbox row, or return the row already stored."""
    safe_node = required_text(node_id, "node_id")
    safe_attempt = required_text(attempt_id, "attempt_id")
    normalized_reason = reason_text(reason)
    plan_id, node_key, node_state = _load_node(connection, project_id, safe_node)
    attempt_node, attempt_no, attempt_state = _load_attempt(connection, safe_attempt)
    if attempt_node != safe_node:
        attempt_scope(safe_node, safe_attempt)

    stable_id = inbox_id(project_id, safe_node, safe_attempt, normalized_reason)
    kind = inbox_kind(normalized_reason)
    stored = _load_inbox(connection, stable_id)
    if stored is not None:
        return decode_item(
            stored,
            attempt_id=safe_attempt,
            reason=reason,
            node_status=node_state,
            attempt_status=attempt_state,
            node_key=node_key,
            attempt_no=attempt_no,
            replayed=True,
        )

    stamp = now_ms()
    cursor = connection.execute(
        INSERT_INBOX,
        (stable_id, plan_id, safe_node, kind, normalized_reason, stamp),
    )
    try:
        inserted = cursor.rowcount == 1
    finally:
        cursor.close()
    stored = _load_inbox(connection, stable_id)
    if stored is None:
        raise sqlite3.IntegrityError("plan_inbox row disappeared after insert")
    return decode_item(
        stored,
        attempt_id=safe_attempt,
        reason=reason,
        node_status=node_state,
        attempt_status=attempt_state,
        node_key=node_key,
        attempt_no=attempt_no,
        replayed=not inserted,
    )


def _load_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
) -> tuple[str, str, NodeStatus]:
    row = one(connection, SELECT_NODE, (node_id, project_id))
    if row is None:
        missing_node(node_id)
    plan_id = required_text(row[0], "plan_id")
    node_key = required_text(row[1], "node_key")
    return plan_id, node_key, node_status(row[2])


def _load_attempt(
    connection: sqlite3.Connection,
    attempt_id: str,
) -> tuple[str, int, AttemptStatus]:
    row = one(connection, SELECT_ATTEMPT, (attempt_id,))
    if row is None:
        missing_attempt(attempt_id)
    node_id = required_text(row[0], "node_id")
    attempt_no = integer(row[1], "attempt_no")
    return node_id, attempt_no, attempt_status(row[2])


def _load_inbox(
    connection: sqlite3.Connection,
    stable_id: str,
) -> tuple[object, ...] | None:
    return one(connection, SELECT_INBOX, (stable_id,))


__all__ = ["add_plan_inbox_once"]
