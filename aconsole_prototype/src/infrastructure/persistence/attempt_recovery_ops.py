"""Reconcile running L2 attempts from a previous boot in one writer commit.

The callback runs after the published writer opened ``BEGIN IMMEDIATE``. It
first reads every running attempt whose node lease belongs to another boot or
to a legacy NULL row, then ends each attempt and returns its node through the
domain transition. A current-boot lease is invisible to the read, so it is
never extended, cleared, or remapped. Gate receipts and operation replays are
not part of either statement. A failure on any later row rolls every earlier
attempt and node back with the caller's transaction.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.recover_attempts_dto import (
    AbandonedAttempt,
    RecoverySummary,
)
from domain.enums.domain_enums import AttemptStatus
from infrastructure.persistence.attempt_recovery_sql import (
    ABANDON_ATTEMPT,
    SELECT_STALE_ATTEMPTS,
)
from infrastructure.persistence.attempt_recovery_support import (
    StaleAttempt,
    parse_stale_attempt,
    recovered_status,
    return_stale_node,
)
from infrastructure.persistence.plan_queries import all_rows
from infrastructure.persistence.plan_validation import now_ms

_FAILURE_REASON = "boot_recovered"


def recover_stale_attempts(
    connection: sqlite3.Connection,
    project_id: str,
    boot_id: str,
) -> RecoverySummary:
    """Abandon running attempts of another boot and return their nodes."""
    rows = all_rows(
        connection,
        SELECT_STALE_ATTEMPTS,
        (project_id, AttemptStatus.RUNNING.value, boot_id),
    )
    stale = [parse_stale_attempt(row) for row in rows]
    stamp = now_ms()
    if not stale:
        return _summary(project_id, boot_id, 0, (), stamp)

    abandoned: list[AbandonedAttempt] = []
    nodes: dict[str, StaleAttempt] = {}
    for item in stale:
        if not _abandon_attempt(connection, item, stamp):
            continue
        abandoned.append(
            AbandonedAttempt(
                attempt_id=item.attempt_id,
                node_id=item.node_id,
                node_key=item.node_key,
                attempt_no=item.attempt_no,
                lease_id=item.lease_id,
                previous_boot_id=item.lease_boot_id,
                node_status=recovered_status(item),
                abandoned_at_epoch_ms=stamp,
            )
        )
        _ = nodes.setdefault(item.node_id, item)

    for item in nodes.values():
        return_stale_node(connection, item, boot_id, stamp)
    return _summary(project_id, boot_id, len(stale), tuple(abandoned), stamp)


def _abandon_attempt(
    connection: sqlite3.Connection,
    item: StaleAttempt,
    stamp: int,
) -> bool:
    cursor = connection.execute(
        ABANDON_ATTEMPT,
        (
            AttemptStatus.ABANDONED.value,
            stamp,
            _FAILURE_REASON,
            item.attempt_id,
            AttemptStatus.RUNNING.value,
        ),
    )
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    return changed == 1


def _summary(
    project_id: str,
    boot_id: str,
    scanned: int,
    attempts: tuple[AbandonedAttempt, ...],
    stamp: int,
) -> RecoverySummary:
    return RecoverySummary(
        project_id=project_id,
        boot_id=boot_id,
        scanned=scanned,
        abandoned=len(attempts),
        attempts=attempts,
        recovered_at_epoch_ms=stamp,
    )


__all__ = ["recover_stale_attempts"]
