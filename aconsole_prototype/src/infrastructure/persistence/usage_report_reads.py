"""Saved token usage per local day, agent, model and session.

One row is the smallest slice the Tokens panel shows; days, months, years and
breakdowns are sums of these rows, so every figure on the panel comes from the
same events. Requests that spent nothing are left out.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

_REPORT = """SELECT strftime('%Y-%m-%d', recorded_at_epoch_ms / 1000, 'unixepoch', 'localtime')
    AS day, COALESCE(work_session_id, '') AS owner, agent_kind AS agent, model_name AS model,
    COUNT(*) AS requests, SUM(fresh_input_tokens) AS fresh, SUM(cache_write_tokens) AS cache_write,
    SUM(output_tokens) AS output, SUM(cache_read_tokens) AS cache_read
    FROM token_usage_events WHERE project_id = ? AND (? IS NULL OR work_session_id = ?)
    AND fresh_input_tokens + cache_write_tokens + output_tokens + cache_read_tokens > 0
    GROUP BY day, owner, agent, model ORDER BY day, owner, agent, model"""


def usage_rows(
    connection: sqlite3.Connection, project_id: str, session_id: str | None = None,
) -> tuple[dict[str, object], ...]:
    with closing(connection.execute(_REPORT, (project_id, session_id, session_id))) as cursor:
        names = [column[0] for column in cursor.description]
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(dict(zip(names, row, strict=True)) for row in rows)


def session_titles(connection: sqlite3.Connection, project_id: str) -> dict[str, str]:
    """Titles of the sessions that still exist; usage of deleted ones stays counted."""
    with closing(connection.execute(
        "SELECT session_id, title FROM work_sessions WHERE project_id = ?", (project_id,),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return {str(ident): str(title) for ident, title in rows}
