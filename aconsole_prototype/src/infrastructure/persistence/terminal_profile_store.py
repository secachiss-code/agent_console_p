"""Agent executables, and session profiles saved in settings before state revision 0011."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import TypeGuard

import msgspec

from infrastructure.persistence.project_registry_store import ProjectRegistryQuery


def profile_executable(settings: ProjectRegistryQuery, profile: str) -> Path | None:
    with closing(settings.execute(
        "SELECT command_path FROM agent_profiles WHERE agent_id = ?", (profile,),
    )) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    value = _value(row)
    return Path(value) if value else None


def session_profile(settings: ProjectRegistryQuery, project: str, session: str) -> str | None:
    with closing(settings.execute(
        "SELECT value_json FROM system_settings WHERE key = ?", (_key(project, session),),
    )) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    value = _value(row)
    return msgspec.json.decode(value, type=str) if value else None


def forget_profile(settings: ProjectRegistryQuery, project: str, session: str) -> None:
    settings.execute(
        "DELETE FROM system_settings WHERE key = ?", (_key(project, session),),
    ).close()


def _key(project: str, session: str) -> str:
    return f"browser.session_profile.{project}.{session}"


def _value(row: object) -> str | None:
    if _tuple(row) and len(row) == 1 and isinstance(row[0], str):
        return row[0]
    return None


def _tuple(row: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(row, tuple)
