from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from infrastructure.persistence.project_state_location import (
    data_state_resolver,
    project_state_path,
    state_dir_for,
)


def test_state_lives_under_data_projects(tmp_path: Path) -> None:
    data = tmp_path / "data"
    root = tmp_path / "project"
    root.mkdir()
    resolve = data_state_resolver(lambda _id: root / "state.db", data / "projects")

    path = resolve("prj_a")

    assert path == data / "projects" / "prj_a" / "state.db"
    assert path.parent.is_dir()
    assert list(root.iterdir()) == []


def _legacy(root: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(root / "state.db")
    _ = connection.execute("PRAGMA journal_mode=WAL")
    _ = connection.execute("CREATE TABLE t (v TEXT)")
    _ = connection.execute("INSERT INTO t VALUES ('kept')")
    connection.commit()
    return connection


def _values(path: Path) -> list[tuple[str]]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT v FROM t").fetchall()


def test_closed_legacy_state_is_moved_once(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _legacy(root).close()
    state_dir = tmp_path / "data" / "projects"
    resolve = data_state_resolver(lambda _id: root / "state.db", state_dir)

    path = resolve("prj_a")

    assert _values(path) == [("kept",)]
    assert not any(root.iterdir())
    _ = (root / "state.db").write_bytes(b"stale")
    assert _values(resolve("prj_a")) == [("kept",)]


def test_legacy_state_held_open_is_copied_and_left_in_place(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    holder = _legacy(root)
    try:
        path = data_state_resolver(lambda _id: root / "state.db", tmp_path / "p")("prj_a")
        assert _values(path) == [("kept",)]
        assert (root / "state.db").is_file()
        assert (root / "state.db-wal").exists()
    finally:
        holder.close()


def test_state_dir_follows_settings_file(tmp_path: Path) -> None:
    assert state_dir_for(tmp_path / "data" / "settings.db") == tmp_path / "data" / "projects"
    assert state_dir_for(None) is None


@pytest.mark.parametrize("project_id", ["", ".", "..", "a/b"])
def test_project_id_must_be_one_component(tmp_path: Path, project_id: str) -> None:
    with pytest.raises(ValueError, match="single path component"):
        _ = project_state_path(tmp_path, project_id)
