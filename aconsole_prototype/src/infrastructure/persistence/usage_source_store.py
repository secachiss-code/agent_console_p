"""Remember which provider logs belong to each browser session.

A CLI tab can close before its usage is read, and the daemon can restart; the
log paths therefore live in ``system_settings`` next to the session profile.
"""

from __future__ import annotations

from contextlib import closing
from time import time_ns

import msgspec

from infrastructure.agents.usage_log_dto import UsageLogSource
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery

_PREFIX = "usage_sources"


def save_sources(
    settings: ProjectRegistryQuery, project: str, session: str,
    sources: tuple[UsageLogSource, ...],
) -> bool:
    """Add ``sources`` to the session's list; return whether anything changed."""
    known = load_sources(settings, project, session)
    merged = (*known, *(source for source in sources if source not in known))
    if len(merged) == len(known):
        return False
    settings.execute(
        """INSERT INTO system_settings (key, value_json, updated_at_epoch_ms) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
        rev = system_settings.rev + 1, updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
        (_key(project, session), msgspec.json.encode(merged).decode(), time_ns() // 1_000_000),
    ).close()
    return True


def load_sources(
    settings: ProjectRegistryQuery, project: str, session: str | None = None,
) -> tuple[UsageLogSource, ...]:
    """Return the sources of one session, or of every session in ``project``."""
    if session is not None:
        query, params = "SELECT value_json FROM system_settings WHERE key = ?", (
            _key(project, session),)
    else:
        query, params = (
            "SELECT value_json FROM system_settings WHERE key LIKE ? ESCAPE '\\' ORDER BY key",
            (_escape(f"{_PREFIX}:{project}:") + "%",),
        )
    with closing(settings.execute(query, params)) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    found: list[UsageLogSource] = []
    for (value,) in rows:
        if isinstance(value, str):
            try:
                found.extend(msgspec.json.decode(value, type=tuple[UsageLogSource, ...]))
            except msgspec.DecodeError:
                continue
    return tuple(found)


def _key(project: str, session: str) -> str:
    return f"{_PREFIX}:{project}:{session}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
