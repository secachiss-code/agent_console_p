"""Conditional session writes used by the H11/H12/H13 session unit of work.

The helpers stay separate from the D17 repository so the transaction boundary
and the owner predicate each remain small. ``update_writer_if_owner`` requires
an already open writer transaction and returns whether exactly one row changed.
``archive_session_state`` applies the same guarded-write rule to the H13
archive transition.
"""

from __future__ import annotations

import sqlite3
import time

from domain.entities.work_session import WorkSession
from infrastructure.persistence.session_sql import (
    UPDATE_SESSION_ARCHIVE,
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


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


__all__ = ["archive_session_state", "update_writer_if_owner"]
