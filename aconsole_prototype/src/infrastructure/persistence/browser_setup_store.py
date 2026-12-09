"""Persist the workspace selected by the local browser and new agent profiles."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from time import time_ns
from typing import TypeGuard

from infrastructure.persistence.project_registry_store import ProjectRegistryQuery

_SELECTION = "browser.workspace_root"


def selected_root(settings: ProjectRegistryQuery) -> Path | None:
    with closing(settings.execute(
        "SELECT value_json FROM system_settings WHERE key = ?", (_SELECTION,),
    )) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if not _row(row) or len(row) != 1 or not isinstance(row[0], str):
        return None
    value: object = json.loads(row[0])  # pyright: ignore[reportAny]
    return Path(value) if isinstance(value, str) and value else None


def save_selection(settings: ProjectRegistryQuery, root: Path) -> None:
    settings.execute(
        """INSERT INTO system_settings (key, value_json, updated_at_epoch_ms) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
        rev = system_settings.rev + 1, updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
        (_SELECTION, json.dumps(str(root)), time_ns() // 1_000_000),
    ).close()


def insert_profile(settings: ProjectRegistryQuery, name: str, executable: Path) -> bool:
    with closing(settings.execute(
        """INSERT INTO agent_profiles
        (agent_id, display_name, command_path, default_target_id, updated_at_epoch_ms)
        VALUES (?, ?, ?, ?, ?) ON CONFLICT(agent_id) DO NOTHING""",
        (name, name, str(executable), "agent", time_ns() // 1_000_000),
    )) as cursor:
        return cursor.rowcount == 1


def _row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
