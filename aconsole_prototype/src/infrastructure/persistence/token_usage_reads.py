"""Read committed token totals and the state of the sources behind them."""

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


def source_states(
    connection: sqlite3.Connection, session_id: str | None,
) -> tuple[tuple[str, str, str], ...]:
    """``(agent, state, detail)`` of every bound provider session."""
    with closing(connection.execute(
        """SELECT agent_kind, state, detail FROM usage_sources
        WHERE ? IS NULL OR work_session_id = ? ORDER BY updated_at_epoch_ms""",
        (session_id, session_id),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple((str(agent), str(state), str(detail)) for agent, state, detail in rows)


def unlinked_sessions(connection: sqlite3.Connection, project_id: str) -> tuple[str, ...]:
    """Titles of sessions with neither saved usage nor a provider session."""
    with closing(connection.execute(
        """SELECT title FROM work_sessions WHERE project_id = ?
        AND session_id NOT IN (SELECT work_session_id FROM usage_sources)
        AND session_id NOT IN (SELECT work_session_id FROM token_usage_events
                               WHERE work_session_id IS NOT NULL)
        ORDER BY created_at_epoch_ms""", (project_id,),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(str(title) for title, in rows)
