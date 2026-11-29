"""Restore and save a ``WorkSession`` aggregate inside one project scope.

``get`` binds ``(session_id, project_id)``; ``save`` upserts with the same
guard, so one project cannot read or overwrite another's session. The mapper
restores ``SessionStatus``, boolean flags, nullable writer and base-ref OID;
an unknown status or bad flag is a ``sqlite3.IntegrityError``. ``save`` uses
the caller's connection and never begins or commits a transaction.
"""

from __future__ import annotations

import sqlite3
import time
from typing import TypedDict, TypeGuard, final

from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.session_sql import (
    SAVE_SESSION,
    SELECT_SESSION,
    SESSION_COLUMNS,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool


class _SessionFields(TypedDict):
    session_id: str
    project_id: str
    title: str
    worktree_path: str
    status: SessionStatus
    writer_tab_id: str | None
    workspace_removed: bool
    is_isolated_worker: bool
    base_ref_oid: str | None


def row_to_session_fields(row: tuple[object, ...]) -> _SessionFields:
    """Validate one selected row and map it to ``WorkSession`` fields."""
    if len(row) != len(SESSION_COLUMNS):
        shape = f"{len(row)} columns, expected {len(SESSION_COLUMNS)}"
        raise sqlite3.IntegrityError(f"work_sessions row has an unexpected shape ({shape})")
    return _SessionFields(
        session_id=_required_text(row[0], "session_id"),
        project_id=_required_text(row[1], "project_id"),
        title=_required_text(row[2], "title"),
        worktree_path=_required_text(row[3], "worktree_path"),
        status=_status(row[4]),
        writer_tab_id=_optional_text(row[5], "writer_tab_id"),
        workspace_removed=_flag(row[6], "workspace_removed"),
        is_isolated_worker=_flag(row[7], "is_isolated_worker"),
        base_ref_oid=_optional_text(row[8], "base_ref_oid"),
    )


def load_session(
    connection: sqlite3.Connection,
    project_id: str,
    session_id: str,
) -> WorkSession | None:
    """Read one session by both ids, or return ``None`` when it is absent."""
    cursor = connection.execute(SELECT_SESSION, (session_id, project_id))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not _is_row(raw):
        raise sqlite3.IntegrityError("work_sessions row is not a tuple")
    return WorkSession(**row_to_session_fields(raw))


def save_session(connection: sqlite3.Connection, session: WorkSession) -> None:
    """Upsert ``session`` under ``(session_id, project_id)`` without committing.

    The conflict update is guarded by the stored project id. A session id that
    already belongs to another project matches no update and raises
    ``sqlite3.IntegrityError`` instead of changing the foreign row.
    """
    now_ms = _now_ms()
    values: tuple[object, ...] = (
        session.session_id,
        session.project_id,
        session.title,
        session.worktree_path,
        _status(session.status).value,
        session.writer_tab_id,
        _int_flag(session.workspace_removed),
        _int_flag(session.is_isolated_worker),
        session.base_ref_oid,
        now_ms,
        now_ms,
    )
    cursor = connection.execute(SAVE_SESSION, values)
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    if changed != 1:
        raise sqlite3.IntegrityError("work_sessions session_id belongs to another project")


@final
class SessionRepository:
    """A project-scoped reader with an explicitly supplied write connection.

    The source may be one connection or the published read pool. Extra
    constructor arguments are ignored for compatibility with callers that pass
    the writer beside the read pool.
    """

    def __init__(self, source: object = None, *alternates: object) -> None:
        self._source: sqlite3.Connection | SqliteReadPool = _reader(source, alternates)

    def get(self, project_id: str, session_id: str) -> WorkSession | None:
        if isinstance(self._source, sqlite3.Connection):
            return load_session(self._source, project_id, session_id)
        with self._source.connection() as connection:
            return load_session(connection, project_id, session_id)

    def save(self, connection: sqlite3.Connection, session: WorkSession) -> None:
        save_session(connection, session)


WorkSessionRepository = SessionRepository
SqliteSessionRepository = SessionRepository


def _reader(
    first: object,
    alternates: tuple[object, ...],
) -> sqlite3.Connection | SqliteReadPool:
    for candidate in (first, *alternates):
        if isinstance(candidate, SqliteReadPool):
            return candidate
        if isinstance(candidate, sqlite3.Connection):
            return candidate
    raise TypeError("SessionRepository needs a connection or read pool")


def _required_text(value: object, column: str) -> str:
    if not isinstance(value, str):
        raise _integrity(column, "must be text")
    return value


def _optional_text(value: object, column: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _integrity(column, "must be text or NULL")
    return value


def _status(value: object) -> SessionStatus:
    if not isinstance(value, str):
        raise _integrity("status", "must be text")
    try:
        return SessionStatus(value)
    except ValueError:
        raise _integrity("status", f"has unknown value {value!r}") from None


def _flag(value: object, column: str) -> bool:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _integrity(column, "must be the integer 0 or 1")
    if value == 0:
        return False
    if value == 1:
        return True
    raise _integrity(column, "must be the integer 0 or 1")


def _int_flag(value: bool) -> int:
    return 1 if value else 0


def _integrity(column: str, problem: str) -> sqlite3.IntegrityError:
    return sqlite3.IntegrityError(f"work_sessions.{column} {problem}")


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = [
    "SessionRepository",
    "SqliteSessionRepository",
    "WorkSessionRepository",
    "load_session",
    "row_to_session_fields",
    "save_session",
]
