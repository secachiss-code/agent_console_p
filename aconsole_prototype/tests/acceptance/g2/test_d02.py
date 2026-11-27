from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TypeGuard

import pytest
import sqlcipher3

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.settings_connection import open_settings_connection

_MARKER = "control-value"


def test_plain_sqlite_is_rejected_and_does_not_create_the_file(tmp_path: Path) -> None:
    target = tmp_path / "settings.db"
    opened: list[str] = []

    def connect(database: str) -> sqlite3.Connection:
        opened.append(database)
        return sqlite3.connect(database)

    with pytest.raises(AconsoleError) as caught:
        _ = open_settings_connection(target, "plain-key", connect=connect)

    assert opened == [":memory:"]
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []
    assert caught.value.code == ErrorCode.POLICY_UNSUPPORTED
    assert caught.value.category == ErrorCategory.INFRA
    _assert_secret_hidden(caught.value, "plain-key")


def test_sqlcipher_reopens_the_stored_control_value(tmp_path: Path) -> None:
    target = tmp_path / "settings.db"
    key = "corr'ect-key"
    opened: list[str] = []

    def connect(database: str) -> sqlcipher3.Connection:
        opened.append(database)
        return sqlcipher3.connect(database)

    first = open_settings_connection(target, key, connect=connect)
    try:
        _store(first, _MARKER)
        payload = target.read_bytes()
        assert len(payload) > 0
        assert not payload.startswith(b"SQLite format 3")
        assert opened == [":memory:", str(target)]
    finally:
        first.close()

    second = open_settings_connection(target, key, connect=connect)
    try:
        assert _cell(second, "SELECT value FROM control") == _MARKER
    finally:
        second.close()


def test_wrong_key_leaves_the_control_value_readable(tmp_path: Path) -> None:
    target = tmp_path / "settings.db"
    key = "correct-key"
    connection = open_settings_connection(target, key, connect=sqlcipher3.connect)
    try:
        _store(connection, _MARKER)
    finally:
        connection.close()

    wrong = "wrong-key"
    with pytest.raises(AconsoleError) as caught:
        _ = open_settings_connection(target, wrong, connect=sqlcipher3.connect)

    assert caught.value.code == ErrorCode.INVALID_PARAMS
    assert caught.value.category == ErrorCategory.SECURITY
    _assert_secret_hidden(caught.value, key, wrong)

    again = open_settings_connection(target, key, connect=sqlcipher3.connect)
    try:
        assert _cell(again, "SELECT value FROM control") == _MARKER
    finally:
        again.close()


@pytest.mark.parametrize("key", ["", None])
def test_missing_key_does_not_create_the_file(tmp_path: Path, key: str | None) -> None:
    target = tmp_path / "settings.db"
    opened: list[str] = []

    def connect(database: str) -> sqlite3.Connection:
        opened.append(database)
        return sqlcipher3.connect(database)

    with pytest.raises(AconsoleError) as caught:
        _ = open_settings_connection(target, key, connect=connect)

    assert opened == []
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []
    assert caught.value.code == ErrorCode.INVALID_PARAMS
    assert caught.value.category == ErrorCategory.VALIDATION


def test_default_connector_opens_sqlcipher(tmp_path: Path) -> None:
    target = tmp_path / "settings.db"
    connection = open_settings_connection(target, "default-key")
    try:
        _store(connection, _MARKER)
        assert not target.read_bytes().startswith(b"SQLite format 3")
    finally:
        connection.close()

    again = open_settings_connection(target, "default-key")
    try:
        assert _cell(again, "SELECT value FROM control") == _MARKER
    finally:
        again.close()


def _store(connection: sqlite3.Connection, marker: str) -> None:
    _ = connection.execute("CREATE TABLE control (value TEXT NOT NULL)")
    _ = connection.execute("INSERT INTO control (value) VALUES (?)", (marker,))
    connection.commit()


def _cell(connection: sqlite3.Connection, sql: str) -> object:
    raw: object = connection.execute(sql).fetchone()  # pyright: ignore[reportAny]
    if raw is None or not _is_row(raw) or len(raw) == 0:
        raise AssertionError("missing row")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _assert_secret_hidden(error: AconsoleError, *secrets: str) -> None:
    visible = " ".join((str(error), error.message, error.hint or "", repr(dict(error.details))))
    cause = error.__cause__
    if cause is not None:
        visible = f"{visible} {cause}"
    for secret in secrets:
        assert secret not in visible
