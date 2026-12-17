"""Read committed token totals; reports and source states are read by ``usage_report_reads``."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from application.use_cases.usage_totals import UsageTotals
from infrastructure.persistence.token_usage_sql import PROJECT_SUMMARY, SESSION_SUMMARY


def read_totals(
    connection: sqlite3.Connection, project_id: str, session_id: str | None = None,
) -> UsageTotals:
    sql = PROJECT_SUMMARY if session_id is None else SESSION_SUMMARY
    params = (project_id,) if session_id is None else (project_id, session_id)
    with closing(connection.execute(sql, params)) as cursor:
        raw: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    if raw is None or len(raw) != 8:
        raise RuntimeError("token usage aggregate has an unexpected shape")
    *counters, cost = raw
    events, fresh, cache_read, cache_write, output, calls, size = (
        value if isinstance(value, int) else 0 for value in counters)
    return UsageTotals(
        project_id=project_id, event_count=events, fresh_input_tokens=fresh,
        cache_read_tokens=cache_read, cache_write_tokens=cache_write, output_tokens=output,
        mcp_calls=calls, mcp_bytes=size,
        cost_usd_est=float(cost) if events and isinstance(cost, (int, float)) else None,
    )
