"""Token usage of the model runs of fixes, as the provider logs gave it."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import NamedTuple


class UsageTotals(NamedTuple):
    events: int
    fresh_in: int
    cache_read: int
    cache_write: int
    output: int
    cost_usd: float
    requests: int


def usage_totals(
    connection: sqlite3.Connection, project: str, *, session: str = "",
    provider_sessions: tuple[str, ...] = (),
) -> UsageTotals:
    """Sums of one usage session, or of the given provider sessions."""
    where, values = "project_id = ?", [project]
    if session:
        where += " AND work_session_id = ?"
        values.append(session)
    if provider_sessions:
        where += f" AND provider_session_id IN ({', '.join('?' * len(provider_sessions))})"
        values.extend(provider_sessions)
    with closing(connection.execute(
        f"""SELECT COUNT(*), COALESCE(SUM(fresh_input_tokens), 0),
        COALESCE(SUM(cache_read_tokens), 0), COALESCE(SUM(cache_write_tokens), 0),
        COALESCE(SUM(output_tokens), 0), COALESCE(SUM(cost_usd_est), 0.0),
        COUNT(DISTINCT provider_request_key) FROM token_usage_events WHERE {where}""",
        values)) as cursor:
        rows: list[tuple[int, int, int, int, int, float, int]] = cursor.fetchall()
    return UsageTotals(*rows[0])
