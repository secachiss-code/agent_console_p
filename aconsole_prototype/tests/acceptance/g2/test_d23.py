from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.migrations.settings import upgrade
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.settings_connection import open_settings_connection

_KEY = "corr'ect-key"
_INSERT = " ".join(
    (
        "INSERT INTO projects_registry",
        "(project_id, display_name, root_path, state_db_path,",
        "is_active, last_opened_at_epoch_ms, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_STORED = " ".join(
    (
        "SELECT project_id, root_path, is_active",
        "FROM projects_registry ORDER BY project_id",
    )
)
type _Call = tuple[str, tuple[object, ...]]


@dataclass(frozen=True, slots=True)
class _Access:
    project_ids: frozenset[str]


class _Spy:
    def __init__(self, inner: sqlite3.Connection) -> None:
        self._inner: sqlite3.Connection = inner
        self.calls: list[_Call] = []

    def execute(
        self,
        sql: str,
        parameters: Sequence[object] = (),
        /,
    ) -> sqlite3.Cursor:
        bound = tuple(parameters)
        self.calls.append((sql, bound))
        return self._inner.execute(sql, bound)


def test_allowed_id_returns_its_stored_root_and_a_foreign_id_is_refused(
    tmp_path: Path,
) -> None:
    root_a = str(tmp_path / "project-a")
    root_b = str(tmp_path / "project-b")
    requested = str(tmp_path / "from-the-request")
    assert root_a.endswith("/project-a")
    assert root_b.endswith("/project-b")
    database = tmp_path / "settings.db"
    upgrade(database, _KEY, "0001")
    connection = open_settings_connection(database, _KEY)
    try:
        _insert(connection, "A", root_a, 1)
        _insert(connection, "B", root_b, 0)
        connection.commit()
        spy = _Spy(connection)
        store = ProjectRegistryStore(spy)
        only_a = _Access(frozenset({"A"}))

        found = store.find(only_a, "A")
        assert found.project_id == "A"
        assert found.root_path == root_a
        assert found.root_path != root_b
        assert found.root_path != requested
        assert found.root_path != f"{root_a}/state.db"
        assert found.is_active is True
        assert not hasattr(found, "status")
        assert len(spy.calls) == 1
        _assert_lookup(spy.calls[0], "A", root_a, root_b)

        before = len(spy.calls)
        with pytest.raises(AconsoleError) as foreign:
            _ = store.find(only_a, "B")
        assert foreign.value.code == ErrorCode.ROLE_FORBIDDEN
        assert foreign.value.category == ErrorCategory.SECURITY
        assert spy.calls[before:] == []
        _assert_roots_hidden(foreign.value, root_a, root_b)

        before = len(spy.calls)
        with pytest.raises(AconsoleError) as hidden:
            _ = store.find(only_a, "C")
        assert hidden.value.code == ErrorCode.ROLE_FORBIDDEN
        assert spy.calls[before:] == []

        before = len(spy.calls)
        with pytest.raises(AconsoleError) as missing:
            _ = store.find(_Access(frozenset({"C"})), "C")
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        assert missing.value.category == ErrorCategory.VALIDATION
        assert spy.calls[before + 1 :] == []
        _assert_lookup(spy.calls[before], "C", root_a, root_b)
        _assert_roots_hidden(missing.value, root_a, root_b)
    finally:
        connection.close()

    assert _rows(database) == (("A", root_a, 1), ("B", root_b, 0))
    assert not Path(root_a).exists()
    assert not Path(root_b).exists()
    assert not Path(requested).exists()


def _insert(
    connection: sqlite3.Connection,
    project_id: str,
    root_path: str,
    is_active: int,
) -> None:
    _ = connection.execute(
        _INSERT,
        (
            project_id,
            project_id,
            root_path,
            f"{root_path}/state.db",
            is_active,
            1,
            1,
        ),
    )


def _assert_lookup(call: _Call, project_id: str, root_a: str, root_b: str) -> None:
    sql, params = call
    folded = " ".join(sql.lower().split())
    assert folded.startswith("select ")
    assert "insert " not in folded
    assert "update " not in folded
    assert "delete " not in folded
    assert " from projects_registry " in f" {folded} "
    assert "where project_id = ?" in folded
    assert "status" not in folded
    assert "root_path" in folded
    assert "is_active" in folded
    assert params == (project_id,)
    assert f"'{project_id}'" not in sql
    assert f'"{project_id}"' not in sql
    assert root_a not in sql
    assert root_b not in sql


def _assert_roots_hidden(error: AconsoleError, root_a: str, root_b: str) -> None:
    visible = " ".join((str(error), error.message, error.hint or "", repr(error.details)))
    assert root_a not in visible
    assert root_b not in visible


def _rows(path: Path) -> tuple[tuple[str, str, int], ...]:
    connection = open_settings_connection(path, _KEY)
    try:
        cursor = connection.execute(_STORED)
        try:
            found: list[tuple[str, str, int]] = []
            while True:
                item = _cursor_row(cursor)
                if item is None:
                    return tuple(found)
                found.append(item)
        finally:
            cursor.close()
    finally:
        connection.close()


def _cursor_row(cursor: sqlite3.Cursor) -> tuple[str, str, int] | None:
    raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if raw is None:
        return None
    if not _is_row(raw) or len(raw) != 3:
        raise AssertionError("registry row")
    project_id, root_path, is_active = raw[0], raw[1], raw[2]
    if (
        not isinstance(project_id, str)
        or not isinstance(root_path, str)
        or not isinstance(is_active, int)
    ):
        raise AssertionError("registry row")
    return (project_id, root_path, is_active)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
