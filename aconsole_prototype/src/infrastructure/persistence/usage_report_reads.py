"""Saved token usage of one project database, read as one snapshot.

``read_project_usage`` runs every SELECT of one report inside one read
transaction, so the collector cannot commit between the rows, the source
states and the session names of the same answer. The transaction ends before
the connection goes back to its pool, an error included.

A closed project is read without migrating it: columns added by later
revisions are read when the file has them, otherwise their value is unknown
(``NULL`` precision of requests, no conflicts, no source list before 0012).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing

from application.use_cases.usage_report_dto import (
    SLOT_MS,
    ProjectUsage,
    SourceState,
    UsageQuery,
    UsageSlot,
)
from infrastructure.persistence.context_delivery_store import delivery_totals
from infrastructure.persistence.usage_cache_reads import cache_cells

_SPENT = "fresh_input_tokens + cache_write_tokens + output_tokens + cache_read_tokens > 0"


def read_project_usage(
    connection: sqlite3.Connection, project_id: str, query: UsageQuery,
) -> ProjectUsage:
    return _snapshot(connection, lambda: _project(connection, project_id, query))


def read_usage_events(
    connection: sqlite3.Connection, project_id: str, query: UsageQuery, *,
    before: tuple[int, str] | None, limit: int,
) -> tuple[list[dict[str, object]], dict[str, str]]:
    """The newest ``limit`` events of the slice older than ``before`` and session titles."""

    def read() -> tuple[list[dict[str, object]], dict[str, str]]:
        columns = _columns(connection, "token_usage_events")
        where, params = _where(project_id, query)
        if before is not None:
            where += (" AND (recorded_at_epoch_ms < ?"
                      " OR (recorded_at_epoch_ms = ? AND event_id < ?))")
            params += [before[0], before[0], before[1]]
        known = "requests_known" if "requests_known" in columns else "NULL"
        rows = _dicts(connection, f"""SELECT event_id, recorded_at_epoch_ms AS at_ms,
            work_session_id AS session_id, agent_kind AS agent, model_name AS model,
            fresh_input_tokens AS fresh, cache_write_tokens AS cache_write,
            cache_read_tokens AS cache_read, output_tokens AS output,
            {known} AS requests_known, plan_id, plan_node_id, attempt_no
            FROM token_usage_events WHERE {where}
            ORDER BY recorded_at_epoch_ms DESC, event_id DESC LIMIT ?""", (*params, limit))
        return rows, _titles(connection, project_id)

    return _snapshot(connection, read)


def _snapshot[T](connection: sqlite3.Connection, read: Callable[[], T]) -> T:
    if connection.in_transaction:
        connection.rollback()
    connection.execute("BEGIN").close()
    try:
        return read()
    finally:
        connection.rollback()


def _project(connection: sqlite3.Connection, project_id: str, query: UsageQuery) -> ProjectUsage:
    columns = _columns(connection, "token_usage_events")
    where, params = _where(project_id, query)
    known = "requests_known" if "requests_known" in columns else "NULL"
    with closing(connection.execute(
        f"""SELECT recorded_at_epoch_ms / {SLOT_MS} * {SLOT_MS} AS slot,
        COALESCE(work_session_id, '') AS owner, agent_kind, model_name, COUNT(*),
        SUM({known} IS 1), SUM({known} IS NOT 1),
        SUM(fresh_input_tokens), SUM(cache_write_tokens), SUM(cache_read_tokens),
        SUM(output_tokens), CASE WHEN COUNT(cost_usd_est) = COUNT(*) THEN SUM(cost_usd_est) END,
        plan_id, plan_node_id, attempt_no,
        (SELECT title FROM plan_topologies WHERE plan_id = token_usage_events.plan_id
         AND project_id = token_usage_events.project_id),
        (SELECT node_key || ' · ' || title FROM plan_nodes
         WHERE node_id = token_usage_events.plan_node_id)
        FROM token_usage_events WHERE {where}
        GROUP BY slot, owner, agent_kind, model_name, plan_id, plan_node_id, attempt_no""", params,
    )) as cursor:
        raw: list[tuple[object, ...]] = cursor.fetchall()
    slots = tuple(UsageSlot(
        _int(slot), str(owner), str(agent), str(model), *map(_int, rest[:-6]),
        cost_usd_est=float(rest[-6]) if isinstance(rest[-6], (int, float)) else None,
        plan_id=str(rest[-5]) if rest[-5] else None,
        plan_node_id=str(rest[-4]) if rest[-4] else None,
        attempt_no=_int(rest[-3]) if rest[-3] is not None else None,
        plan_title=str(rest[-2]) if rest[-2] is not None else None,
        node_title=str(rest[-1]) if rest[-1] is not None else None,
    ) for slot, owner, agent, model, *rest in raw)
    sources = _sources(connection, query) if _columns(connection, "usage_sources") else None
    orphans = () if query.session_id else _orphans(connection, project_id, sources is not None)
    deliveries = delivery_totals(connection, query.session_id, query.start_ms, query.end_ms,
                                 query.session_ids)
    cache = (cache_cells(connection, where, params,
                         "e.requests_known" if "requests_known" in columns else "NULL")
             if _columns(connection, "cache_request_diagnostics") else None)
    return ProjectUsage(project_id, slots, sources, _titles(connection, project_id), orphans,
                        deliveries=deliveries, cache=cache)



def _where(project_id: str, query: UsageQuery) -> tuple[str, list[object]]:
    where = ["project_id = ? AND recorded_at_epoch_ms >= ? AND recorded_at_epoch_ms < ?", _SPENT]
    params: list[object] = [project_id, query.start_ms, query.end_ms]
    if query.session_id is not None:
        where.append("work_session_id = ?")
        params.append(query.session_id)
    for column, values in (("agent_kind", query.agents), ("model_name", query.models),
                           ("COALESCE(work_session_id, '')", query.session_ids)):
        if values:
            where.append(f"{column} IN ({', '.join('?' * len(values))})")
            params.extend(values)
    return " AND ".join(where), params


def _sources(connection: sqlite3.Connection, query: UsageQuery) -> tuple[SourceState, ...]:
    conflicts = "conflicts" if "conflicts" in _columns(connection, "usage_sources") else "0"
    with closing(connection.execute(
        f"""SELECT agent_kind, provider_session_id, work_session_id, state, detail, is_complete,
        {conflicts} FROM usage_sources WHERE ? IS NULL OR work_session_id = ?
        ORDER BY updated_at_epoch_ms""", (query.session_id, query.session_id),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(SourceState(str(agent), str(provider), str(session), str(state), str(detail),
                             complete == 1, _int(conflict))
                 for agent, provider, session, state, detail, complete, conflict in rows)


def _orphans(connection: sqlite3.Connection, project_id: str, sourced: bool) -> tuple[str, ...]:
    """Titles of sessions with neither saved usage nor a provider session."""
    linked = "AND session_id NOT IN (SELECT work_session_id FROM usage_sources)" if sourced else ""
    with closing(connection.execute(
        f"""SELECT title FROM work_sessions WHERE project_id = ? {linked}
        AND session_id NOT IN (SELECT work_session_id FROM token_usage_events
                               WHERE work_session_id IS NOT NULL)
        ORDER BY created_at_epoch_ms""", (project_id,),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(str(title) for title, in rows)


def _titles(connection: sqlite3.Connection, project_id: str) -> dict[str, str]:
    """Titles of the sessions that still exist; usage of deleted ones stays counted."""
    with closing(connection.execute(
        "SELECT session_id, title FROM work_sessions WHERE project_id = ?", (project_id,),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return {str(ident): str(title) for ident, title in rows}


def _columns(connection: sqlite3.Connection, table: str) -> frozenset[str]:
    with closing(connection.execute(f"PRAGMA table_info({table})")) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return frozenset(str(row[1]) for row in rows)


def _dicts(
    connection: sqlite3.Connection, sql: str, params: tuple[object, ...],
) -> list[dict[str, object]]:
    with closing(connection.execute(sql, params)) as cursor:
        names = [column[0] for column in cursor.description]
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return [dict(zip(names, row, strict=True)) for row in rows]


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
