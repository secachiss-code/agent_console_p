"""SQLite unit of work for the H11 writer acquire and the H12 release.

The published writer serializes the session read, the domain writer decision,
and the guarded owner update in one ``BEGIN IMMEDIATE`` transaction. The
application never commits: :class:`SqliteWriterThread` commits after the
callback returns and rolls the update back when any statement fails.

The update is keyed by the owner that was read, so a stale read cannot take a
worktree from the tab that now owns it. A repeat by the current owner is a
no-op and leaves ``updated_at_epoch_ms`` untouched. Release applies the same
guard in reverse: a late release after a handoff leaves the new owner intact.
"""

from __future__ import annotations

import sqlite3
from typing import final

from application.use_cases.acquire_writer import WriterState
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from infrastructure.persistence.session_repository import load_session
from infrastructure.persistence.session_writer_ops import update_writer_if_owner
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


@final
class SqliteSessionUnitOfWork:
    """A project-scoped session adapter over the published state writer."""

    def __init__(self, project_id: str, writer: SqliteWriterThread) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer

    @property
    def project_id(self) -> str:
        return self._project_id

    async def acquire(self, session_id: str, tab_id: str) -> WriterState:
        return await self._writer.submit(
            lambda connection: self._acquire(connection, session_id, tab_id),
        )

    async def release(self, session_id: str, tab_id: str) -> WriterState:
        return await self._writer.submit(
            lambda connection: self._release(connection, session_id, tab_id),
        )

    def _release(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        tab_id: str,
    ) -> WriterState:
        session = self._load(connection, session_id)
        previous_owner = session.writer_tab_id
        session.release_writer(tab_id)
        if previous_owner != tab_id:
            return _state(session)
        if update_writer_if_owner(connection, session, previous_owner):
            return _state(session)
        return _state(self._load(connection, session_id))

    def _acquire(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        tab_id: str,
    ) -> WriterState:
        session = self._load(connection, session_id)
        previous_owner = session.writer_tab_id
        session.acquire_writer(tab_id)
        if previous_owner == tab_id:
            return _state(session)
        if update_writer_if_owner(connection, session, previous_owner):
            return _state(session)
        return self._reconcile(connection, session_id, tab_id)

    def _reconcile(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        tab_id: str,
    ) -> WriterState:
        """Re-read after a guarded miss and apply the current domain verdict."""
        current = self._load(connection, session_id)
        if current.writer_tab_id == tab_id:
            return _state(current)
        previous_owner = current.writer_tab_id
        current.acquire_writer(tab_id)
        if update_writer_if_owner(connection, current, previous_owner):
            return _state(current)
        raise AconsoleError(
            code=ErrorCode.SERVER_BUSY,
            category=ErrorCategory.INFRA,
            message=f"work session '{session_id}' changed during writer acquire",
            retryable=True,
            hint="Retry session.acquireWriter",
            details={"check": "writer_guard", "session_id": session_id},
        )

    def _load(self, connection: sqlite3.Connection, session_id: str) -> WorkSession:
        session = load_session(connection, self._project_id, session_id)
        if session is None:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"session '{session_id}' was not found in this project",
                details={"check": "session_scope", "session_id": session_id},
            )
        return session


def _state(session: WorkSession) -> WriterState:
    return WriterState(
        session_id=session.session_id,
        project_id=session.project_id,
        writer_tab_id=session.writer_tab_id,
        status=session.status,
    )


__all__ = ["SqliteSessionUnitOfWork"]
