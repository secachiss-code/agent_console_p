"""One JSON value per key in ``system_settings``, shared by every project of this daemon."""

from __future__ import annotations

from contextlib import closing
from time import time_ns

from infrastructure.persistence.project_registry_store import ProjectRegistryQuery


def read_value(settings: ProjectRegistryQuery, key: str) -> str | None:
    with closing(settings.execute(
        "SELECT value_json FROM system_settings WHERE key = ?", (key,),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    value = rows[0][0] if rows else None
    return value if isinstance(value, str) else None


def write_value(settings: ProjectRegistryQuery, key: str, value: str) -> None:
    settings.execute(
        """INSERT INTO system_settings (key, value_json, updated_at_epoch_ms) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
        rev = system_settings.rev + 1, updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
        (key, value, time_ns() // 1_000_000),
    ).close()
