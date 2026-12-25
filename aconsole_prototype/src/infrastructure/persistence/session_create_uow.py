"""SQLite unit of work for H23 session registration.

The writer commits the reservation before the worktree is prepared. A repeat
with the same digest reuses the reserved session id; a different payload under
the same request id is rejected. The session row is published only after the
workspace exists. A failed preparation removes only the directory for the
reserved session id and leaves the reservation for a retry.

The row, its agent profile and ``published`` in the replay outcome are one
commit, and deleting a session keeps the outcome. A published outcome without
a row therefore means the session was deleted: a repeat is refused, it never
creates the row or the directory again.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import final

from application.use_cases.create_session import request_digest, scope_key
from application.use_cases.create_session_protocol import WorktreePreparer
from contracts.snapshot_dto import SessionSnapshot
from core.tools.id_generator import IdGenerator
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.replay_store import (
    ReplayRecord,
    insert_replay,
    load_replay,
    update_outcome,
)
from infrastructure.persistence.session_create_support import (
    SessionCreateOutcome,
    decode_outcome,
    encode_outcome,
    now_ms,
    request_conflict,
    session_deleted,
    session_snapshot,
    unauthorized,
)
from infrastructure.persistence.session_profile_store import store_profile
from infrastructure.persistence.session_repository import load_session, save_session
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_OPERATION = "session.create"
_WORKTREE_DIR = Path(".aconsole") / "worktrees"


@final
class SqliteSessionCreateUnitOfWork:
    """A project-scoped session create adapter over the published writer."""

    def __init__(
        self,
        project_id: str,
        writer: SqliteWriterThread,
        worktrees: WorktreePreparer,
    ) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer
        self._worktrees: WorktreePreparer = worktrees
        self._lock: asyncio.Lock = asyncio.Lock()

    @property
    def project_id(self) -> str:
        return self._project_id

    async def insert_session_once(
        self,
        project_id: str,
        request_id: str,
        title: str,
        profile_id: str,
        root_path: str,
        actor_id: str,
    ) -> SessionSnapshot:
        """Reserve, prepare, and publish one session for ``request_id``."""
        if project_id != self._project_id:
            unauthorized(project_id, self._project_id)
        digest = request_digest(title, profile_id)
        scope = scope_key(project_id, actor_id)
        async with self._lock:
            record, existing = await self._writer.submit(
                lambda connection: self._reserve(
                    connection,
                    scope,
                    request_id,
                    digest,
                ),
            )
            if existing is not None:
                return session_snapshot(existing, profile_id)
            session_id = decode_outcome(record).session_id
            worktree_path = Path(root_path) / _WORKTREE_DIR / session_id
            try:
                await self._worktrees.prepare(worktree_path)
            except BaseException:
                await self._worktrees.cleanup(worktree_path)
                raise
            session = await self._writer.submit(
                lambda connection: self._publish(
                    connection,
                    session_id,
                    title,
                    profile_id,
                    worktree_path,
                    scope,
                    request_id,
                ),
            )
            return session_snapshot(session, profile_id)

    def _reserve(
        self,
        connection: sqlite3.Connection,
        scope: str,
        request_id: str,
        digest: str,
    ) -> tuple[ReplayRecord, WorkSession | None]:
        record = load_replay(connection, _OPERATION, scope, request_id)
        if record is not None:
            if record.request_digest != digest:
                request_conflict(request_id)
            outcome = decode_outcome(record)
            session = load_session(connection, self._project_id, outcome.session_id)
            if session is None and outcome.published:
                session_deleted(request_id, outcome.session_id)
            return record, session
        session_id = IdGenerator.session_id()
        outcome_json = encode_outcome(
            SessionCreateOutcome(session_id=session_id, published=False),
        )
        insert_replay(
            connection,
            _OPERATION,
            scope,
            request_id,
            digest,
            outcome_json,
            now_ms(),
        )
        return ReplayRecord(request_digest=digest, outcome_json=outcome_json), None

    def _publish(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        title: str,
        profile_id: str,
        worktree_path: Path,
        scope: str,
        request_id: str,
    ) -> WorkSession:
        existing = load_session(connection, self._project_id, session_id)
        if existing is not None:
            return existing
        session = WorkSession(
            session_id=session_id,
            project_id=self._project_id,
            title=title,
            worktree_path=str(worktree_path),
            status=SessionStatus.ACTIVE,
        )
        save_session(connection, session)
        store_profile(connection, self._project_id, session_id, profile_id)
        outcome = SessionCreateOutcome(
            session_id=session_id,
            published=True,
            worktree_path=str(worktree_path),
        )
        update_outcome(connection, _OPERATION, scope, request_id, encode_outcome(outcome))
        return session


__all__ = ["SqliteSessionCreateUnitOfWork"]
