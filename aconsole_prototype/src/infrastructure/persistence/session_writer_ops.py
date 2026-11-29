"""Conditional writer update used by the H11 session unit of work.

The helper stays separate from the D17 repository so the transaction boundary
and the owner predicate each remain small. ``update_writer_if_owner`` requires
an already open writer transaction and returns whether exactly one row changed.
"""

from __future__ import annotations

import sqlite3
import time

from domain.entities.work_session import WorkSession
from infrastructure.persistence.session_sql import UPDATE_WRITER_IF_OWNER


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


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


__all__ = ["update_writer_if_owner"]
