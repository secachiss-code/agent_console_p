"""S06: one confirm token is consumed by one conditional update."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard, final

import pytest

from application.interfaces.outbound.confirm_token_protocol import (
    ConsumedConfirmation,
    StoredConfirmToken,
)
from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.confirm_token_store import ConfirmTokenStore
from infrastructure.persistence.migrations.state import upgrade

_NOW = 1_700_000_000_000
_OPEN = _NOW + 1
_HINT = "Request a new preview and confirm the action within 120 seconds"
_TEXT = {
    "digest": "Confirmation token does not match the action",
    "session": "Confirmation token does not match the session",
    "expired": "Confirmation token has expired",
    "reused": "Confirmation token was already used",
}
_INSERT_SESSION = " ".join(
    (
        "INSERT INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status,",
        "workspace_removed, is_isolated_worker,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, 'active', 0, 0, ?, ?)",
    )
)
_READ_TOKENS = " ".join(
    (
        "SELECT token_id, session_id, action_digest, expires_at, consumed_at",
        "FROM confirm_tokens ORDER BY token_id",
    )
)


@dataclass(frozen=True, slots=True)
class _Clock:
    now_ms: int

    def epoch_ms(self) -> int:
        return self.now_ms


@dataclass(frozen=True, slots=True)
class _Session:
    session_id: str


@dataclass(frozen=True, slots=True)
class _Row:
    token_id: str
    session_id: str
    action_digest: str
    expires_at: int
    consumed_at: int | None


@final
class _Gate:
    """Release both consumers into ``consume_once`` together."""

    def __init__(self, inner: ConfirmTokenStore) -> None:
        self._inner: ConfirmTokenStore = inner
        self._lock: threading.Lock = threading.Lock()
        self._barrier: threading.Barrier | None = None
        self.consume_calls: int = 0

    def arm(self, barrier: threading.Barrier) -> None:
        self._barrier = barrier

    def disarm(self) -> None:
        self._barrier = None

    def load(self, token_id: str) -> StoredConfirmToken | None:
        return self._inner.load(token_id)

    def consume_once(
        self,
        token_id: str,
        action_digest: str,
        session_id: str,
        expires_at: int,
    ) -> int | None:
        with self._lock:
            self.consume_calls += 1
            barrier = self._barrier
        if barrier is not None:
            _ = barrier.wait(timeout=5)
        return self._inner.consume_once(token_id, action_digest, session_id, expires_at)


def test_one_open_token_survives_a_bad_digest_and_a_race(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database, "0004")
    _sessions(database)
    clock = _Clock(_NOW)
    store = ConfirmTokenStore(database, clock)
    gate = _Gate(store)
    use_case = ConsumeConfirmToken(gate, clock)
    assert _revision(database) == "0004"
    assert _strict(database) == 1
    assert _columns(database, "confirm_tokens") == (
        "token_id",
        "session_id",
        "action_digest",
        "expires_at",
        "consumed_at",
    )
    assert "consumed_at" not in _columns(database, "approvals")

    store.record("t-main", "s1", "d1", _OPEN)
    opened = _Row("t-main", "s1", "d1", _OPEN, None)
    assert _one(database, "t-main") == opened

    _expect(lambda: use_case.execute(_Session("s1"), "t-main", "d2"), "digest")
    assert gate.consume_calls == 0
    assert _one(database, "t-main") == opened
    assert store.consume_once("t-main", "d2", "s1", _OPEN) is None
    assert _one(database, "t-main") == opened

    results = _race(use_case, gate)
    ok = [item for item in results if isinstance(item, ConsumedConfirmation)]
    bad = [item for item in results if isinstance(item, AconsoleError)]
    unexpected = [
        item for item in results if not isinstance(item, ConsumedConfirmation | AconsoleError)
    ]
    assert unexpected == []
    assert len(ok) == 1
    assert len(bad) == 1
    assert gate.consume_calls == 2
    assert ok[0] == ConsumedConfirmation("t-main", "s1", "d1", _NOW)
    _assert_error(bad[0], "reused")
    assert _consumed(database) == ("t-main",)
    assert _one(database, "t-main") == _Row("t-main", "s1", "d1", _OPEN, _NOW)

    store.record("t-foreign", "s1", "d1", _OPEN)
    store.record("t-expired", "s1", "d1", _NOW)
    _expect(lambda: use_case.execute(_Session("s2"), "t-foreign", "d1"), "session")
    _expect(lambda: use_case.execute(_Session("s1"), "t-expired", "d1"), "expired")
    assert gate.consume_calls == 2
    assert store.consume_once("t-foreign", "d1", "s2", _OPEN) is None
    assert store.consume_once("t-expired", "d1", "s1", _NOW) is None
    assert _one(database, "t-foreign") == _Row("t-foreign", "s1", "d1", _OPEN, None)
    assert _one(database, "t-expired") == _Row("t-expired", "s1", "d1", _NOW, None)
    assert _consumed(database) == ("t-main",)
    assert store.load("t-main") == StoredConfirmToken("t-main", "s1", "d1", _OPEN, _NOW)


def _race(
    use_case: ConsumeConfirmToken,
    gate: _Gate,
) -> list[ConsumedConfirmation | BaseException]:
    barrier = threading.Barrier(2)
    gate.arm(barrier)
    results: list[ConsumedConfirmation | BaseException] = []
    lock = threading.Lock()

    def run() -> None:
        try:
            outcome: ConsumedConfirmation | BaseException = use_case.execute(
                _Session("s1"),
                "t-main",
                "d1",
            )
        except BaseException as exc:
            outcome = exc
        with lock:
            results.append(outcome)

    threads = [
        threading.Thread(target=run, name="s06-a"),
        threading.Thread(target=run, name="s06-b"),
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        if any(thread.is_alive() for thread in threads) and not barrier.broken:
            barrier.abort()
            for thread in threads:
                thread.join(timeout=5)
    finally:
        gate.disarm()
    assert not [thread.name for thread in threads if thread.is_alive()]
    assert len(results) == 2
    return results


def _expect(action: Callable[[], object], reason: str) -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = action()
    _assert_error(caught.value, reason)


def _assert_error(error: AconsoleError, reason: str) -> None:
    assert error.code == ErrorCode.CONFIRM_TOKEN_INVALID
    assert error.category == ErrorCategory.SECURITY
    assert error.retryable is False
    assert error.details["reason"] == reason
    assert error.message == _TEXT[reason]
    assert error.hint == (_HINT if reason == "expired" else None)


def _sessions(path: Path) -> None:
    connection = sqlite3.connect(path, timeout=5)
    try:
        _ = connection.execute("PRAGMA foreign_keys = ON")
        for session_id, project_id, worktree in (
            ("s1", "prj_s1", "/work/s1"),
            ("s2", "prj_s2", "/work/s2"),
        ):
            _ = connection.execute(
                _INSERT_SESSION,
                (session_id, project_id, session_id, worktree, _NOW, _NOW),
            )
        connection.commit()
    finally:
        connection.close()


def _one(path: Path, token_id: str) -> _Row:
    found = [row for row in _tokens(path) if row.token_id == token_id]
    if len(found) != 1:
        raise AssertionError(token_id)
    return found[0]


def _consumed(path: Path) -> tuple[str, ...]:
    return tuple(row.token_id for row in _tokens(path) if row.consumed_at is not None)


def _tokens(path: Path) -> tuple[_Row, ...]:
    return tuple(_row(raw) for raw in _query(path, _READ_TOKENS))


def _columns(path: Path, table: str) -> tuple[str, ...]:
    if table not in {"approvals", "confirm_tokens"}:
        raise AssertionError(table)
    names: list[str] = []
    for raw in _query(path, f"PRAGMA table_info('{table}')"):
        if len(raw) < 2 or not isinstance(raw[1], str):
            raise AssertionError(raw)
        names.append(raw[1])
    return tuple(names)


def _revision(path: Path) -> str:
    rows = _query(path, "SELECT version_num FROM alembic_version")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], str):
        raise AssertionError(rows)
    return rows[0][0]


def _strict(path: Path) -> int:
    rows = _query(path, "SELECT strict FROM pragma_table_list WHERE name = ?", ("confirm_tokens",))
    if len(rows) != 1 or len(rows[0]) != 1:
        raise AssertionError(rows)
    return _epoch(rows[0][0])


def _row(raw: tuple[object, ...]) -> _Row:
    if len(raw) != 5:
        raise AssertionError(raw)
    token_id, session_id, action_digest = raw[0], raw[1], raw[2]
    if (
        not isinstance(token_id, str)
        or not isinstance(session_id, str)
        or not isinstance(action_digest, str)
    ):
        raise AssertionError(raw)
    return _Row(
        token_id,
        session_id,
        action_digest,
        _epoch(raw[3]),
        None if raw[4] is None else _epoch(raw[4]),
    )


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _epoch(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssertionError(value)
    return value


def _query(
    path: Path,
    sql: str,
    params: tuple[object, ...] = (),
) -> tuple[tuple[object, ...], ...]:
    connection = sqlite3.connect(path, timeout=5)
    try:
        _ = connection.execute("PRAGMA query_only = ON")
        cursor = connection.execute(sql, params)
        try:
            return _fetched(cursor)
        finally:
            cursor.close()
    finally:
        connection.close()


def _fetched(cursor: sqlite3.Cursor) -> tuple[tuple[object, ...], ...]:
    found: list[tuple[object, ...]] = []
    while True:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        if raw is None:
            return tuple(found)
        if not _is_row(raw):
            raise AssertionError(raw)
        found.append(raw)
