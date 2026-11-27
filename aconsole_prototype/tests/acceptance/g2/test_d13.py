from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TypeGuard

import pytest

from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

_MARKER = "control-row"


def test_failed_query_returns_the_connection_and_insert_is_rejected(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    _create_control(database)
    created: list[sqlite3.Connection] = []

    def connect(path: Path) -> sqlite3.Connection:
        connection = sqlite3.connect(path)
        _ = connection.execute("PRAGMA foreign_keys = ON")
        _ = connection.execute("PRAGMA journal_mode = WAL")
        created.append(connection)
        return connection

    pool = SqliteReadPool(database, size=1, connect=connect)
    issued: list[sqlite3.Connection] = []
    try:
        with pytest.raises(sqlite3.OperationalError, match="no such column"):
            with pool.connection() as connection:
                issued.append(connection)
                _ = connection.execute("SELECT missing FROM control")
        with pool.connection() as connection:
            issued.append(connection)
            assert _value(connection) == _MARKER
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            with pool.connection() as connection:
                _ = connection.execute(
                    "INSERT INTO control (value) VALUES (?)",
                    ("extra",),
                )
        assert _stored(database) == (_MARKER,)
        assert issued == [created[0], created[0]]
        assert len(created) == 1
    finally:
        pool.close()


def _create_control(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        _ = connection.execute("CREATE TABLE control (value TEXT NOT NULL) STRICT")
        _ = connection.execute("INSERT INTO control (value) VALUES (?)", (_MARKER,))
        connection.commit()
    finally:
        connection.close()


def _stored(path: Path) -> tuple[str, ...]:
    connection = sqlite3.connect(path)
    try:
        return (_value(connection),)
    finally:
        connection.close()


def _value(connection: sqlite3.Connection) -> str:
    cursor = connection.execute("SELECT value FROM control")
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], str):
        raise AssertionError("control row is not a text value")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
