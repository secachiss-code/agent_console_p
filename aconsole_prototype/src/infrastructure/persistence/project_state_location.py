"""Place each project's ``state.db`` under the daemon data directory.

The state database belongs to AConsole, not to the user's project. It lives
at ``<data>/projects/<project_id>/state.db`` next to ``settings.db``. Earlier
builds wrote ``<project root>/state.db``; the first resolve after an upgrade
copies that database into the data directory and removes the old file once no
other connection holds it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

from infrastructure.persistence.private_files import private_folder
from infrastructure.persistence.project_db_registry import (
    STATE_DB_NAME,
    StatePathResolver,
)

_COMPANIONS = ("-wal", "-shm")


def state_dir_for(settings_path: Path | None) -> Path | None:
    """Return ``<data>/projects`` for the directory that holds ``settings.db``."""
    return None if settings_path is None else settings_path.parent / "projects"


def project_state_path(state_dir: Path, project_id: str) -> Path:
    """Return the canonical state database path for one project id."""
    if not project_id or Path(project_id).name != project_id or project_id in {".", ".."}:
        raise ValueError("project id must be a single path component")
    return state_dir / project_id / STATE_DB_NAME


def saved_state_path(state_dir: Path | None, project_id: str, root: Path) -> Path | None:
    """The existing database of a project, wherever it is; nothing is created or moved."""
    paths = [] if state_dir is None else [project_state_path(state_dir, project_id)]
    return next((path for path in (*paths, root / STATE_DB_NAME) if path.is_file()), None)


def adopt_legacy_state(legacy: Path, target: Path) -> None:
    """Copy a ``state.db`` written inside the project root, once.

    The copy goes through the SQLite backup API, which reads a consistent
    snapshot even while another process (an older daemon) still has the file
    open. The legacy files are removed only when no ``-wal``/``-shm`` existed
    before the copy, i.e. nobody held the database; otherwise they stay.
    """
    if target.exists() or not legacy.is_file():
        return
    companions = [legacy.with_name(legacy.name + suffix) for suffix in _COMPANIONS]
    closed = not any(path.exists() for path in companions)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".adopting")
    source = sqlite3.connect(f"{legacy.as_uri()}?mode=ro", uri=True, timeout=5)
    try:
        copy = sqlite3.connect(partial)
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    _ = partial.replace(target)
    if closed:
        for path in (*companions, legacy):
            path.unlink(missing_ok=True)


def data_state_resolver(
    root_of: StatePathResolver,
    state_dir: Path,
) -> Callable[[str], Path]:
    """Wrap a D23 root resolver so that state lives under ``state_dir``.

    ``root_of`` returns the legacy ``<project root>/state.db`` path; it still
    performs the D23 access check before any file is touched.
    """

    def resolve(project_id: str) -> Path:
        legacy = Path(root_of(project_id))
        target = project_state_path(state_dir, project_id)
        adopt_legacy_state(legacy, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        private_folder(state_dir)
        return target

    return resolve
