"""Conditional consume of one confirm token in ``state.db``.

One update rechecks the action, the session, the TTL, and that
``consumed_at`` is empty. One changed row is success. Revision 0005 stays
the index schema, so this table is created beside ``work_sessions``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import NoReturn, TypeGuard, final

from application.interfaces.outbound.confirm_token_protocol import StoredConfirmToken, WallClock
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_DDL = " ".join(
    (
        "CREATE TABLE IF NOT EXISTS confirm_tokens (",
        "token_id TEXT PRIMARY KEY,",
        "session_id TEXT NOT NULL REFERENCES work_sessions(session_id)",
        "ON DELETE CASCADE,",
        "action_digest TEXT NOT NULL,",
        "expires_at INTEGER NOT NULL,",
        "consumed_at INTEGER",
        ") STRICT",
    )
)
_INSERT = " ".join(
    (
        "INSERT INTO confirm_tokens (",
        "token_id, session_id, action_digest, expires_at)",
        "VALUES (?, ?, ?, ?)",
    )
)
_LOAD = " ".join(
    (
        "SELECT token_id, session_id, action_digest, expires_at, consumed_at",
        "FROM confirm_tokens WHERE token_id = ?",
    )
)
_CONSUME = " ".join(
    (
        "UPDATE confirm_tokens SET consumed_at = ?",
        "WHERE token_id = ? AND action_digest = ? AND session_id = ?",
        "AND expires_at = ? AND consumed_at IS NULL AND expires_at > ?",
    )
)


@final
class ConfirmTokenStore:
    """SQLite binding for ``IConfirmTokenStore``. Each call opens its own connection."""

    def __init__(self, path: Path, clock: WallClock) -> None:
        self._path = path
        self._clock = clock
        _run(path, _DDL, ())

    def record(
        self,
        token_id: str,
        session_id: str,
        action_digest: str,
        expires_at: int,
    ) -> None:
        _run(self._path, _INSERT, (token_id, session_id, action_digest, expires_at))

    def load(self, token_id: str) -> StoredConfirmToken | None:
        connection = _open(self._path)
        try:
            cursor = connection.execute(_LOAD, (token_id,))
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        finally:
            connection.close()
        if raw is None:
            return None
        return _token(raw)

    def consume_once(
        self,
        token_id: str,
        action_digest: str,
        session_id: str,
        expires_at: int,
    ) -> int | None:
        now = self._clock.epoch_ms()
        connection = _open(self._path)
        try:
            changed = _consume(
                connection,
                (now, token_id, action_digest, session_id, expires_at, now),
            )
        except Exception:
            _rollback(connection)
            raise
        finally:
            connection.close()
        if not changed:
            return None
        return now


def _run(path: Path, sql: str, parameters: tuple[object, ...]) -> None:
    connection = _open(path)
    try:
        cursor = connection.execute(sql, parameters)
        cursor.close()
    finally:
        connection.close()


def _consume(connection: sqlite3.Connection, parameters: tuple[object, ...]) -> bool:
    _statement(connection, "BEGIN IMMEDIATE")
    before = connection.total_changes
    cursor = connection.execute(_CONSUME, parameters)
    cursor.close()
    if connection.total_changes - before != 1:
        _rollback(connection)
        return False
    _statement(connection, "COMMIT")
    return True


def _open(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        _statement(connection, "PRAGMA foreign_keys = ON")
        _statement(connection, "PRAGMA busy_timeout = 5000")
        if _cell(connection, "PRAGMA journal_mode = WAL") != "wal":
            _fail("confirm token store did not enable WAL")
        if _cell(connection, "PRAGMA foreign_keys") != 1:
            _fail("confirm token store did not enable foreign keys")
    except Exception:
        connection.close()
        raise
    return connection


def _token(raw: object) -> StoredConfirmToken:
    if not _is_row(raw) or len(raw) != 5:
        _fail("confirm token row is not readable")
    token_id, session_id, action_digest = raw[0], raw[1], raw[2]
    if not isinstance(token_id, str) or not isinstance(session_id, str):
        _fail("confirm token row is not readable")
    if not isinstance(action_digest, str):
        _fail("confirm token row is not readable")
    return StoredConfirmToken(
        token_id=token_id,
        session_id=session_id,
        action_digest=action_digest,
        expires_at=_epoch(raw[3]),
        consumed_at=None if raw[4] is None else _epoch(raw[4]),
    )


def _cell(connection: sqlite3.Connection, sql: str) -> object:
    cursor = connection.execute(sql)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not _is_row(raw) or len(raw) != 1:
        _fail("confirm token pragma returned no value")
    return raw[0]


def _epoch(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail("confirm token clock is not an integer")
    return value


def _statement(connection: sqlite3.Connection, sql: str) -> None:
    cursor = connection.execute(sql)
    cursor.close()


def _rollback(connection: sqlite3.Connection) -> None:
    try:
        _statement(connection, "ROLLBACK")
    except sqlite3.Error:
        return


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _fail(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message=message,
    )
