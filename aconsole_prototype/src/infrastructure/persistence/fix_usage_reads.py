"""Token usage of the model runs of fixes, as the provider logs gave it."""

from __future__ import annotations

import json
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
    query = """SELECT COUNT(*), COALESCE(SUM(fresh_input_tokens), 0),
        COALESCE(SUM(cache_read_tokens), 0), COALESCE(SUM(cache_write_tokens), 0),
        COALESCE(SUM(output_tokens), 0), COALESCE(SUM(cost_usd_est), 0.0),
        COUNT(DISTINCT provider_request_key) FROM token_usage_events
        WHERE project_id = ? AND (? = '' OR work_session_id = ?)
        AND (? OR provider_session_id IN (SELECT value FROM json_each(?)))"""
    values: list[object] = [
        project, session, session, not provider_sessions, json.dumps(list(provider_sessions)),
    ]
    with closing(connection.execute(query, values)) as cursor:
        rows: list[tuple[int, int, int, int, int, float, int]] = cursor.fetchall()
    return UsageTotals(*rows[0])
