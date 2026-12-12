"""Rename, archive, restore and delete browser sessions in a project state database."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from time import time_ns

_SET_TITLE = (
    "UPDATE work_sessions SET title = ?, updated_at_epoch_ms = ? "
    + "WHERE project_id = ? AND session_id = ?"
)
_SET_STATUS = (
    "UPDATE work_sessions SET status = ?, writer_tab_id = NULL, updated_at_epoch_ms = ? "
    + "WHERE project_id = ? AND session_id = ?"
)
_DELETE = "DELETE FROM work_sessions WHERE project_id = ? AND session_id = ?"


def set_title(connection: sqlite3.Connection, project: str, session: str, title: str) -> None:
    with closing(connection.execute(_SET_TITLE, (title, _now(), project, session))):
        pass


def set_status(connection: sqlite3.Connection, project: str, session: str, status: str) -> None:
    """``status`` is ``active`` or ``archived``; the table's check constraint guards it."""
    with closing(connection.execute(_SET_STATUS, (status, _now(), project, session))):
        pass


def delete_session(connection: sqlite3.Connection, project: str, session: str) -> None:
    """Approvals and handovers go with the row through their cascading foreign keys."""
    with closing(connection.execute(_DELETE, (project, session))):
        pass


def _now() -> int:
    return time_ns() // 1_000_000
