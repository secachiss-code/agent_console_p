"""Web dialogs as a part of work sessions. Writers run in the caller's transaction."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from contracts.web_session import WEB_PROFILE
from core.tools.id_generator import IdGenerator
from infrastructure.persistence.web_sql import cell, now_ms, rows, run

_FRESH_MS = 7 * 24 * 3600 * 1000
"""Older dialogs without an open question come as archived sessions."""
_LOOSE = """SELECT t.task_id, t.continues, t.title, t.updated_at_epoch_ms FROM web_tasks t
    WHERE t.origin_session NOT LIKE 'concept:%'
    AND NOT EXISTS (SELECT 1 FROM work_sessions s WHERE s.session_id = t.session_id)
    ORDER BY t.rowid"""


def adopt(connection: sqlite3.Connection, project_id: str, root: Path) -> tuple[str, ...]:
    """Give every dialog without a session one; a dialog that moved stays with its source.

    Returns the sessions it has made. A second call finds nothing to do."""
    made: list[str] = []
    for task_id, continues, title, updated in rows(connection, _LOOSE):
        session = _source(connection, str(continues))
        if session is None:
            session = IdGenerator.session_id()
            made.append(session)
            _ = run(connection, """INSERT INTO work_sessions (session_id, project_id, title,
                worktree_path, status, profile_id, created_at_epoch_ms, updated_at_epoch_ms)
                VALUES (?, ?, ?, ?, 'active', ?, ?, ?)""", session, project_id, str(title),
                    str(root / ".aconsole" / "worktrees" / session), WEB_PROFILE,
                    int(str(updated)), int(str(updated)))
        _ = run(connection, "UPDATE web_tasks SET session_id = ? WHERE task_id = ?",
                session, str(task_id))
    for session in made:
        _ = run(connection, """UPDATE work_sessions SET status = 'archived' WHERE session_id = ?
            AND NOT EXISTS (SELECT 1 FROM web_tasks t WHERE t.session_id = ?
                AND (t.updated_at_epoch_ms > ? OR EXISTS (SELECT 1 FROM web_questions q
                    WHERE q.task_id = t.task_id AND q.state NOT IN ('answered', 'cancelled'))))""",
                session, session, now_ms() - _FRESH_MS)
    return tuple(made)


def forget_dialogs(connection: sqlite3.Connection, session_id: str) -> bool:
    """Delete the dialogs of a session; ``False`` while a click still has to be reconciled."""
    if cell(connection, """SELECT 1 FROM web_questions q JOIN web_tasks t USING (task_id)
            WHERE t.session_id = ? AND q.state IN ('submitting', 'uncertain') LIMIT 1""",
            (session_id,)) is not None:
        return False
    for table in ("web_tasks", "web_files", "web_options"):
        _ = run(connection, f"DELETE FROM {table} WHERE session_id = ?", session_id)
    return True


def _source(connection: sqlite3.Connection, task_id: str) -> str | None:
    """The Web session of the dialog that was taken over, unless another one goes on there."""
    found = cell(connection, """SELECT s.session_id FROM web_tasks t
        JOIN work_sessions s ON s.session_id = t.session_id AND s.profile_id = ?
        WHERE t.task_id = ? AND NOT EXISTS (SELECT 1 FROM web_tasks other
            WHERE other.continues = t.task_id AND other.session_id = t.session_id)""",
                 (WEB_PROFILE, task_id))
    return None if found is None else str(found)
