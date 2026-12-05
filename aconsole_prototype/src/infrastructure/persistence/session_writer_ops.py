"""Conditional session writes used by the H11/H12/H13/H14 session unit of work.

The helpers stay separate from the D17 repository so the transaction boundary
and the owner predicate each remain small. ``update_writer_if_owner`` requires
an already open writer transaction and returns whether exactly one row changed.
``archive_session_state`` applies the same guarded-write rule to the H13
archive transition; ``restore_session_state`` reverses it for H14 only while
the stored workspace is present. ``save_handover`` records the H09 writer
transfer in that same transaction, so an owner change never commits without its
handover row.
"""

from __future__ import annotations

import sqlite3
import time
import uuid

from domain.entities.work_session import WorkSession
from infrastructure.persistence.session_sql import (
    INSERT_HANDOVER,
    UPDATE_SESSION_ARCHIVE,
    UPDATE_SESSION_RESTORE,
    UPDATE_WRITER_IF_OWNER,
)


def update_writer_if_owner(
    connection: sqlite3.Connection,
    session: WorkSession,
    expected_owner: str | None,
) -> bool:
    """Persist ``session.writer_tab_id`` only while ``expected_owner`` is stored.

    The UPDATE is scoped by ``(session_id, project_id)``, requires an active
    session, and uses SQLite's null-safe ``IS`` for the previous owner. The
    caller keeps the transaction boundary; this function never commits.
    """
    values: tuple[object, ...] = (
        session.writer_tab_id,
        _now_ms(),
        session.session_id,
        session.project_id,
        expected_owner,
    )
    cursor = connection.execute(UPDATE_WRITER_IF_OWNER, values)
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    return changed == 1


def archive_session_state(
    connection: sqlite3.Connection,
    session: WorkSession,
) -> bool:
    """Persist the archived fields only while the stored session is active.

    The UPDATE is scoped by ``(session_id, project_id)``. A repeat archive or a
    concurrent transition changes zero rows, so the caller can re-read and
    return the committed state without a second transition. The caller keeps
    the transaction boundary; this function never commits.
    """
    values: tuple[object, ...] = (
        1 if session.workspace_removed else 0,
        _now_ms(),
        session.session_id,
        session.project_id,
    )
    cursor = connection.execute(UPDATE_SESSION_ARCHIVE, values)
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    return changed == 1


def restore_session_state(
    connection: sqlite3.Connection,
    session: WorkSession,
) -> bool:
    """Persist the active status only while the stored session is archived.

    The UPDATE is scoped by ``(session_id, project_id)`` and requires the
    stored ``workspace_removed`` flag to still be 0. A removed workspace, a
    repeat restore of an active row, or a concurrent transition changes zero
    rows, so the caller can return the committed state or the domain refusal
    without a second transition. The caller keeps the transaction boundary;
    this function never commits.
    """
    values: tuple[object, ...] = (
        _now_ms(),
        session.session_id,
        session.project_id,
    )
    cursor = connection.execute(UPDATE_SESSION_RESTORE, values)
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    return changed == 1


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def save_handover(
    connection: sqlite3.Connection,
    session_id: str,
    previous_tab_id: str,
    new_tab_id: str,
) -> str:
    """Insert the H09 handover for ``previous_tab_id`` -> ``new_tab_id``.

    The caller keeps the transaction boundary; this function never commits.
    The target tab is recorded in the done summary because the handover table
    has no separate target column. An insert failure rolls back the owner
    update from the same transaction.
    """
    handover_id = f"hnd_{uuid.uuid7().hex}"
    goal = f"worktree writer handoff from {previous_tab_id} to {new_tab_id}"
    done_summary = f"writer ownership transferred to tab {new_tab_id}"
    values: tuple[object, ...] = (
        handover_id,
        session_id,
        previous_tab_id,
        goal,
        done_summary,
        _now_ms(),
    )
    cursor = connection.execute(INSERT_HANDOVER, values)
    cursor.close()
    return handover_id


__all__ = [
    "archive_session_state",
    "restore_session_state",
    "save_handover",
    "update_writer_if_owner",
]
