"""Write the prompt cache diagnostics of provider requests (state revision 0023).

Runs on the project writer inside the transaction of ``save_batch``, after the
events: one row per request whose usage row exists, keyed like the usage row.
A repeat of a known request keeps the first row. The time since the previous
request and a change of model are taken from the last row of the same
provider session, so they hold across reads and restarts.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing

from application.use_cases.cache_miss_cause import cause, ttl_ms
from application.use_cases.cache_policy import CacheStats
from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.cache_observation import CacheObservation

_INSERT = """INSERT INTO cache_request_diagnostics (
    project_id, agent_kind, provider_request_key, event_id, work_session_id,
    provider_session_id, model_name, observed_at_ms, gap_ms, effort, model_changed,
    tools_changed, compacted, resumed, config_changed, effort_changed, cache_write_5m,
    cache_write_1h, observed_ttl, metric_source, cause_code, cause_origin, comparison_ref,
    coverage) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT DO NOTHING"""


def save_observations(
    connection: sqlite3.Connection, project: str, events: Iterable[TokenUsageEvent],
    observations: Iterable[CacheObservation],
) -> int:
    """Store what is known of each request's cache; return how many rows were new."""
    known = {item.request_key: item for item in observations if item.request_key}
    previous: dict[tuple[str, str], tuple[int | None, str, int | None, str | None]] = {}
    added = 0
    # In the order of the log: an event without a time keeps its place.
    for event in events:
        key = event.provider_request_key
        if not key:
            continue
        seen = known.get(key, CacheObservation(request_key=key, metric_source="usage_log"))
        ident = _event_id(connection, project, event.agent_kind, key)
        if ident is None:
            continue
        session = event.provider_session_id or event.work_session_id or ""
        place = (event.agent_kind, session)
        if place not in previous:
            previous[place] = _last(connection, event.agent_kind, session)
        before_at, before_model, before_1h, before_key = previous[place]
        at = event.recorded_at_epoch_ms
        gap = at - before_at if at is not None and before_at is not None else None
        first = before_key is None
        flags = set(seen.flags)
        if _known(before_model) and _known(event.model_name) \
                and before_model != event.model_name:
            flags.add("model_changed")
        found = cause(
            event.agent_kind, fresh=event.fresh_input_tokens, write=event.cache_write_tokens,
            read=event.cache_read_tokens, flags=tuple(sorted(flags)),
            gap_ms=max(gap, 0) if gap is not None else None, first=first,
            ttl=ttl_ms(event.agent_kind, before_1h))
        with closing(connection.execute(_INSERT, (
            project, event.agent_kind, key, ident, event.work_session_id, session or None,
            event.model_name, at, max(gap, 0) if gap is not None else None, seen.effort or None,
            *(int(name in flags) for name in (
                "model_changed", "tools_changed", "compacted", "resumed", "config_changed",
                "effort_changed")),
            seen.write_5m, seen.write_1h, _ttl(seen), seen.metric_source, found.code,
            found.origin, before_key, seen.coverage,
        ))) as cursor:
            added += cursor.rowcount
        model = event.model_name if _known(event.model_name) else before_model
        previous[place] = (at if at is not None else before_at, model,
                           seen.write_1h or before_1h, key)
    return added


def _known(model: str | None) -> bool:
    return bool(model) and model != "unknown"


def _ttl(seen: CacheObservation) -> str | None:
    """The lifetime of the cache writes the log reported: ``5m``, ``1h`` or ``mixed``."""
    short, long = bool(seen.write_5m), bool(seen.write_1h)
    return "mixed" if short and long else "1h" if long else "5m" if short else None


def _event_id(
    connection: sqlite3.Connection, project: str, agent: str, key: str,
) -> str | None:
    with closing(connection.execute(
        """SELECT event_id FROM token_usage_events
        WHERE project_id = ? AND agent_kind = ? AND provider_request_key = ?""",
        (project, agent, key),
    )) as cursor:
        row: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return str(row[0]) if row is not None else None


def _last(
    connection: sqlite3.Connection, agent: str, session: str,
) -> tuple[int | None, str, int | None, str | None]:
    """Time, model, 1h write and key of the newest request of the provider session."""
    with closing(connection.execute(
        """SELECT observed_at_ms, model_name, cache_write_1h, provider_request_key
        FROM cache_request_diagnostics WHERE agent_kind = ? AND provider_session_id = ?
        ORDER BY observed_at_ms DESC LIMIT 1""", (agent, session),
    )) as cursor:
        row: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    if row is None:
        return None, "", None, None
    at, model, long, key = row
    return (at if isinstance(at, int) else None, str(model or ""),
            long if isinstance(long, int) else None, str(key))


def cache_stats(connection: sqlite3.Connection, project: str, agent: str) -> CacheStats:
    """Observed requests of one agent kind that «Авто» weighs; nothing before 0023."""
    with closing(connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cache_request_diagnostics'",
    )) as cursor:
        if cursor.fetchone() is None:
            return CacheStats()
    with closing(connection.execute(
        """SELECT COUNT(*),
        SUM(d.gap_ms > 300000 AND d.gap_ms <= 3600000),
        SUM(CASE WHEN d.gap_ms > 300000 AND d.gap_ms <= 3600000
            THEN e.cache_write_tokens END),
        SUM(e.cache_write_tokens), SUM(d.cache_write_1h)
        FROM cache_request_diagnostics AS d JOIN token_usage_events AS e
        ON e.event_id = d.event_id WHERE d.project_id = ? AND d.agent_kind = ?
        AND e.requests_known = 1""",
        (project, agent),
    )) as cursor:
        row: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    if row is None:
        return CacheStats()
    values = [value if isinstance(value, int) else 0 for value in row]
    return CacheStats(*values)
