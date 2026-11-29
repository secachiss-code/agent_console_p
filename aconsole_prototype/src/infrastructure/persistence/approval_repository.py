"""Resolve one pending approval exactly once inside a transaction.

``decide`` applies a single conditional UPDATE keyed by ``approval_id``,
``session_id`` and ``nonce``. Only a pending row strictly before its 540 s
hold deadline can accept Allow, Deny, or Release. A Timeout is itself the
expiry operation and may commit at or after the deadline.

When the UPDATE matches no row, the stored row is read in the same
transaction. A resolved row returns the decision that already won; a row that
is still pending past its deadline returns ``expired``; a nonce or session
mismatch is refused without changing the row. The caller's transaction is
reused when one is open, otherwise ``decide`` owns a ``BEGIN IMMEDIATE`` /
``COMMIT`` pair.
"""

from __future__ import annotations

import sqlite3
from typing import final

from domain.enums.domain_enums import ApprovalDecision
from infrastructure.persistence.approval_decision_ops import (
    APPROVAL_HOLD_MS,
    STATUS_BY_DECISION,
    coerce_decision,
    required_now,
    required_text,
    update_pending,
)
from infrastructure.persistence.approval_result_dto import (
    DecisionOutcome,
    DecisionResult,
)
from infrastructure.persistence.approval_stored_result import stored_result
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def decide(
    conn: sqlite3.Connection,
    session_id: str,
    approval_id: str,
    nonce: str,
    decision: ApprovalDecision,
    now_ms: int,
) -> DecisionResult:
    """Save the first terminal decision for one pending approval.

    Returns ``applied`` when this call changed the row, ``existing`` when a
    stored terminal decision is returned to a losing caller, and ``expired``
    when the row is still pending but its deadline has passed.
    """
    chosen = coerce_decision(decision)
    _ = required_text(session_id, "session_id")
    _ = required_text(approval_id, "approval_id")
    _ = required_text(nonce, "nonce")
    _ = required_now(now_ms)
    status = STATUS_BY_DECISION[chosen]
    owned = not conn.in_transaction
    if owned:
        conn.execute("BEGIN IMMEDIATE").close()
    try:
        affected = update_pending(
            conn,
            session_id=session_id,
            approval_id=approval_id,
            nonce=nonce,
            decision=chosen,
            status=status,
            now_ms=now_ms,
        )
        if affected == 1:
            result = DecisionResult(
                approval_id=approval_id,
                outcome=DecisionOutcome.APPLIED,
                status=status,
                resolved_at_epoch_ms=now_ms,
            )
        else:
            result = stored_result(conn, session_id, approval_id, nonce, now_ms)
    except BaseException:
        if owned and conn.in_transaction:
            conn.execute("ROLLBACK").close()
        raise
    if owned:
        try:
            conn.execute("COMMIT").close()
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK").close()
            raise
    return result


@final
class ApprovalRepository:
    """A D21 facade for callers that prefer a repository object."""

    def decide(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        now_ms: int,
    ) -> DecisionResult:
        return decide(conn, session_id, approval_id, nonce, decision, now_ms)

    async def decide_async(
        self,
        writer: SqliteWriterThread,
        session_id: str,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        now_ms: int,
    ) -> DecisionResult:
        def operation(connection: sqlite3.Connection) -> DecisionResult:
            return decide(connection, session_id, approval_id, nonce, decision, now_ms)

        return await writer.submit(operation)


__all__ = [
    "APPROVAL_HOLD_MS",
    "ApprovalRepository",
    "DecisionOutcome",
    "DecisionResult",
    "decide",
]
