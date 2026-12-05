"""Apply one H09 writer handoff inside the caller's writer transaction.

The helper loads the session by ``(session_id, project_id)``, requires the
authenticated tab to still be the stored owner, calls the domain handoff, and
writes the new owner together with exactly one handover row. The caller keeps
the transaction boundary; a failed handover insert rolls the owner update back.
"""

from __future__ import annotations

import sqlite3

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.session_repository import load_session
from infrastructure.persistence.session_writer_ops import (
    save_handover,
    update_writer_if_owner,
)


def apply_handoff(
    connection: sqlite3.Connection,
    project_id: str,
    session_id: str,
    tab_id: str,
    new_tab_id: str,
) -> WorkSession:
    """Transfer the stored writer from ``tab_id`` to ``new_tab_id``."""
    session = _load(connection, project_id, session_id)
    previous_owner = session.writer_tab_id
    if session.status is not SessionStatus.ACTIVE:
        _ = session.handoff_writer(new_tab_id)
    if previous_owner is None or previous_owner != tab_id:
        raise _writer_busy(session_id, previous_owner, tab_id)
    if previous_owner == new_tab_id:
        return session
    _ = session.handoff_writer(new_tab_id)
    if not update_writer_if_owner(connection, session, previous_owner):
        current = _load(connection, project_id, session_id)
        raise _writer_busy(session_id, current.writer_tab_id, tab_id)
    _ = save_handover(connection, session_id, previous_owner, new_tab_id)
    return session


def _load(connection: sqlite3.Connection, project_id: str, session_id: str) -> WorkSession:
    session = load_session(connection, project_id, session_id)
    if session is None:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"session '{session_id}' was not found in this project",
            details={"check": "session_scope", "session_id": session_id},
        )
    return session


def _writer_busy(session_id: str, owner_tab_id: str | None, caller_tab_id: str) -> AconsoleError:
    if owner_tab_id is None:
        message = f"work session '{session_id}' has no active writer"
        hint = "Acquire the writer before requesting a handoff"
    else:
        message = f"work session '{session_id}' is owned by tab '{owner_tab_id}'"
        hint = "Handoff from the current writer tab or acquire the writer"
    return AconsoleError(
        code=ErrorCode.WORKTREE_BUSY,
        category=ErrorCategory.DOMAIN,
        message=message,
        hint=hint,
        details={
            "check": "writer",
            "session_id": session_id,
            "owner_tab_id": owner_tab_id,
            "caller_tab_id": caller_tab_id,
        },
    )


__all__ = ["apply_handoff"]
