"""The agent profile stored in a session's own row of the project database."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

_SELECT = "SELECT profile_id FROM work_sessions WHERE project_id = ? AND session_id = ?"
_UPDATE = "UPDATE work_sessions SET profile_id = ? WHERE project_id = ? AND session_id = ?"


def stored_profile(pool: SqliteReadPool, project: str, session: str) -> str | None:
    """``None`` when the session is absent or was written before revision 0011."""
    with (
        pool.connection() as connection,
        closing(connection.execute(_SELECT, (project, session))) as cursor,
    ):
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if isinstance(row, tuple) and row and isinstance(row[0], str):
        return row[0]
    return None


def store_profile(
    connection: sqlite3.Connection, project: str, session: str, profile: str,
) -> None:
    """Write inside the caller's transaction."""
    with closing(connection.execute(_UPDATE, (profile, project, session))):
        pass
