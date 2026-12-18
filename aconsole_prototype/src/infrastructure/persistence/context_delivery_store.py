"""The project setting «Экономия контекста» and the sizes of answers delivered to agents.

The setting lives in ``system_settings`` of the daemon, one key per project;
it is off until a person turns it on. Deliveries live in the project database.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from time import time_ns

from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_PREFIX = "context_economy:"


def context_economy(settings: ProjectRegistryQuery, project: str) -> bool:
    return read_value(settings, _PREFIX + project) == "true"


def set_context_economy(settings: ProjectRegistryQuery, project: str, on: bool) -> None:
    write_value(settings, _PREFIX + project, "true" if on else "false")


def insert_delivery(
    connection: sqlite3.Connection, session: str, tool: str, mode: str, size: int,
    truncated: bool, *, unchanged: bool = False,
) -> None:
    connection.execute(
        """INSERT INTO context_deliveries (id, work_session_id, tool, mode, bytes, truncated,
        at_ms, unchanged) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (f"cd_{uuid.uuid7().hex}", session, tool, mode, size, int(truncated),
         time_ns() // 1_000_000, int(unchanged)),
    ).close()


def delivery_totals(
    connection: sqlite3.Connection, session: str | None, start_ms: int, end_ms: int,
    sessions: tuple[str, ...] = (),
) -> tuple[tuple[str, str, int, int, int, int], ...]:
    """``(mode, tool, answers, bytes, truncated, unchanged)`` of the period.

    Nothing before 0022; ``unchanged`` is 0 before 0023."""
    with closing(connection.execute("PRAGMA table_info(context_deliveries)")) as cursor:
        columns = {str(row[1]) for row in cursor.fetchall()}  # pyright: ignore[reportAny]
    if not columns:
        return ()
    unchanged = "SUM(unchanged)" if "unchanged" in columns else "0"
    where = "at_ms >= ? AND at_ms < ? AND (? IS NULL OR work_session_id = ?)"
    params: list[object] = [start_ms, end_ms, session, session]
    if sessions:
        where += f" AND work_session_id IN ({', '.join('?' * len(sessions))})"
        params.extend(sessions)
    with closing(connection.execute(
        f"""SELECT mode, tool, COUNT(*), SUM(bytes), SUM(truncated), {unchanged}
        FROM context_deliveries WHERE {where} GROUP BY mode, tool ORDER BY mode, tool""", params,
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple((str(mode), str(tool), _int(answers), _int(size), _int(cut), _int(same))
                 for mode, tool, answers, size, cut, same in rows)


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
