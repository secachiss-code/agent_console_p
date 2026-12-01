"""Durable idempotency rows used by H23 session creation.

The store works on the caller's writer connection and never begins or commits
a transaction. The primary key is ``(operation, scope_key, request_id)``; the
scope key is a canonical JSON tuple, so project and actor ids cannot collide
through a separator.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import TypeGuard

_SELECT_REPLAY = " ".join(
    (
        "SELECT request_digest, outcome_json FROM operation_replays",
        "WHERE operation = ? AND scope_key = ? AND request_id = ?",
    )
)

_INSERT_REPLAY = " ".join(
    (
        "INSERT INTO operation_replays (",
        "operation, scope_key, request_id, request_digest, outcome_json,",
        "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)",
    )
)

_UPDATE_OUTCOME = " ".join(
    (
        "UPDATE operation_replays SET outcome_json = ?",
        "WHERE operation = ? AND scope_key = ? AND request_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class ReplayRecord:
    """One stored request digest and its committed outcome JSON."""

    request_digest: str
    outcome_json: str


def load_replay(
    connection: sqlite3.Connection,
    operation: str,
    scope_key: str,
    request_id: str,
) -> ReplayRecord | None:
    """Read one replay row, or return ``None`` when the request is new."""
    cursor = connection.execute(
        _SELECT_REPLAY,
        (operation, scope_key, request_id),
    )
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not _is_row(raw) or len(raw) != 2:
        raise sqlite3.IntegrityError("operation_replays row has an unexpected shape")
    digest, outcome = raw
    if not isinstance(digest, str) or not isinstance(outcome, str):
        raise sqlite3.IntegrityError("operation_replays row is not text")
    return ReplayRecord(request_digest=digest, outcome_json=outcome)


def insert_replay(
    connection: sqlite3.Connection,
    operation: str,
    scope_key: str,
    request_id: str,
    request_digest: str,
    outcome_json: str,
    created_at_epoch_ms: int,
) -> None:
    """Insert one reservation without committing."""
    cursor = connection.execute(
        _INSERT_REPLAY,
        (
            operation,
            scope_key,
            request_id,
            request_digest,
            outcome_json,
            created_at_epoch_ms,
        ),
    )
    cursor.close()


def update_outcome(
    connection: sqlite3.Connection,
    operation: str,
    scope_key: str,
    request_id: str,
    outcome_json: str,
) -> None:
    """Replace the outcome of one existing reservation without committing."""
    cursor = connection.execute(
        _UPDATE_OUTCOME,
        (outcome_json, operation, scope_key, request_id),
    )
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    if changed != 1:
        raise sqlite3.IntegrityError("operation_replays row was not updated")


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = [
    "ReplayRecord",
    "insert_replay",
    "load_replay",
    "update_outcome",
]
