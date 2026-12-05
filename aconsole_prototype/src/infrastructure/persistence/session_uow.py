"""SQLite unit of work for the H11 writer and the H12/H13/H14/H09 session state.

The published writer serializes the session read, the domain writer decision,
and the guarded owner update in one ``BEGIN IMMEDIATE`` transaction. The
application never commits: :class:`SqliteWriterThread` commits after the
callback returns and rolls the update back when any statement fails.

The update is keyed by the owner that was read, so a stale read cannot take a
worktree from the tab that now owns it. A repeat by the current owner is a
no-op and leaves ``updated_at_epoch_ms`` untouched. Release applies the same
guard in reverse: a late release after a handoff leaves the new owner intact.
The H09 handoff stores the new owner and its handover row in the same
transaction.

The H13 archive uses one guarded transition from ``active`` to ``archived``.
An already archived session is returned from the stored row without an UPDATE,
so a repeat cannot move the timestamp or apply a second removal record. The H14
restore applies the reverse guarded transition only while the stored
``workspace_removed`` flag is false; an active repeat is returned without an
UPDATE, and a removed workspace is refused by the domain.
"""

from __future__ import annotations

import sqlite3
from typing import final

from application.use_cases.acquire_writer import WriterState
from contracts.snapshot_dto import SessionSnapshot
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.session_handoff_ops import apply_handoff
from infrastructure.persistence.session_repository import load_session
from infrastructure.persistence.session_writer_ops import (
    archive_session_state,
    restore_session_state,
    update_writer_if_owner,
)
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

    async def handoff(
        self,
        session_id: str,
        tab_id: str,
        new_tab_id: str,
    ) -> WriterState:
        return await self._writer.submit(
            lambda connection: _state(
                apply_handoff(
                    connection,
                    self._project_id,
                    session_id,
                    tab_id,
                    new_tab_id,
                )
            ),
        )

    async def archive(
        self,
        session_id: str,
        workspace_removed: bool,
    ) -> SessionSnapshot:
        return await self._writer.submit(
            lambda connection: self._archive(connection, session_id, workspace_removed),
        )

    async def restore(self, session_id: str) -> SessionSnapshot:
        return await self._writer.submit(
            lambda connection: self._restore(connection, session_id),
        )

    def _archive(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        workspace_removed: bool,
    ) -> SessionSnapshot:
        session = self._load(connection, session_id)
        if session.status is SessionStatus.ARCHIVED:
            return _snapshot(session)
        session.archive(workspace_removed=workspace_removed)
        if archive_session_state(connection, session):
            return _snapshot(session)
        return _snapshot(self._load(connection, session_id))

    def _restore(
        self,
        connection: sqlite3.Connection,
        session_id: str,
    ) -> SessionSnapshot:
        session = self._load(connection, session_id)
        if session.status is SessionStatus.ACTIVE:
            return _snapshot(session)
        session.restore()
        if restore_session_state(connection, session):
            return _snapshot(session)
        return self._reconcile_restore(connection, session_id)

    def _reconcile_restore(
        self,
        connection: sqlite3.Connection,
        session_id: str,
    ) -> SessionSnapshot:
        """Re-read after a guarded miss and apply the current domain verdict."""
        current = self._load(connection, session_id)
        if current.status is SessionStatus.ACTIVE:
            return _snapshot(current)
        current.restore()
        if restore_session_state(connection, current):
            return _snapshot(current)
        raise AconsoleError(
            code=ErrorCode.SERVER_BUSY,
            category=ErrorCategory.INFRA,
            message=f"work session '{session_id}' changed during restore",
            retryable=True,
            hint="Retry session.restore",
            details={"check": "restore_guard", "session_id": session_id},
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


def _snapshot(session: WorkSession) -> SessionSnapshot:
    return SessionSnapshot(
        session_id=session.session_id,
        project_id=session.project_id,
        title=session.title,
        status=session.status.value,
        writer_tab_id=session.writer_tab_id,
    )


__all__ = ["SqliteSessionUnitOfWork"]
