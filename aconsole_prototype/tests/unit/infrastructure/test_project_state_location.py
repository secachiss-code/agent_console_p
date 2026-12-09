from __future__ import annotations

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


def test_legacy_state_in_project_root_is_moved_once(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    for suffix in ("", "-wal", "-shm"):
        _ = (root / f"state.db{suffix}").write_bytes(suffix.encode() or b"db")
    state_dir = tmp_path / "data" / "projects"
    resolve = data_state_resolver(lambda _id: root / "state.db", state_dir)

    path = resolve("prj_a")

    assert path.read_bytes() == b"db"
    assert (state_dir / "prj_a" / "state.db-wal").read_bytes() == b"-wal"
    assert (state_dir / "prj_a" / "state.db-shm").read_bytes() == b"-shm"
    assert not any(root.iterdir())
    _ = (root / "state.db").write_bytes(b"stale")
    assert resolve("prj_a").read_bytes() == b"db"


def test_state_dir_follows_settings_file(tmp_path: Path) -> None:
    assert state_dir_for(tmp_path / "data" / "settings.db") == tmp_path / "data" / "projects"
    assert state_dir_for(None) is None


@pytest.mark.parametrize("project_id", ["", ".", "..", "a/b"])
def test_project_id_must_be_one_component(tmp_path: Path, project_id: str) -> None:
    with pytest.raises(ValueError, match="single path component"):
        _ = project_state_path(tmp_path, project_id)
