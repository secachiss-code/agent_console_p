"""SQL used by the D21 approval decision repository.

The update is one conditional statement keyed by ``approval_id``,
``session_id`` and ``nonce``. It only touches a row that is still pending and
is strictly before its 540 s hold deadline. A terminal Timeout is the expiry
operation itself and may commit at or after that deadline.
"""

from __future__ import annotations

SELECT_APPROVAL = " ".join(
    (
        "SELECT approval_id, session_id, nonce, status,",
        "created_at_epoch_ms, resolved_at_epoch_ms",
        "FROM approvals WHERE approval_id = ?",
    )
)

RESOLVE_PENDING = " ".join(
    (
        "UPDATE approvals",
        "SET status = ?, resolved_at_epoch_ms = ?, resolved_by = ?",
        "WHERE approval_id = ? AND session_id = ? AND nonce = ?",
        "AND status = 'pending'",
        "AND (? = 'timeout' OR ? < created_at_epoch_ms + ?)",
    )
)

__all__ = ["RESOLVE_PENDING", "SELECT_APPROVAL"]
