"""Keep provider sessions of one project with their confirmed read position.

Every function runs on the project writer, inside one transaction per call of
``submit``; ``save_batch`` therefore commits usage events and the position
they were read up to together, or neither of them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from time import time_ns

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from application.use_cases.token_usage_validation import validated
from infrastructure.agents.usage_log_dto import (
    StoredUsageSource,
    UsageBatch,
    UsageCursor,
    UsageLogKind,
    UsageLogSource,
    UsageSource,
)
from infrastructure.persistence.cache_diagnostics_store import save_observations
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.token_usage_telemetry import insert_event

_LEGACY_PREFIX = "usage_sources"
_CURSOR = msgspec.json.Decoder(UsageCursor)
_LEGACY = msgspec.json.Decoder(tuple[UsageLogSource, ...])
_COLUMNS = """SELECT agent_kind, provider_session_id, work_session_id, log_path, executable,
    cursor_json, state, detail, is_complete FROM usage_sources"""


def bind_source(connection: sqlite3.Connection, source: UsageSource) -> None:
    """Bind a provider session; a resumed one keeps its position and may change its owner."""
    connection.execute(
        """INSERT INTO usage_sources (agent_kind, provider_session_id, work_session_id, log_path,
        executable, state, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, 'linked', ?)
        ON CONFLICT(agent_kind, provider_session_id) DO UPDATE SET
        work_session_id = excluded.work_session_id, is_complete = 0,
        log_path = COALESCE(excluded.log_path, usage_sources.log_path),
        executable = COALESCE(excluded.executable, usage_sources.executable),
        updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
        (source.kind.value, source.provider_session_id, source.session_id, source.path,
         source.executable, _now()),
    ).close()


def mark_unlinked(
    connection: sqlite3.Connection, session: str, agent: str, detail: str,
) -> None:
    """Record a CLI whose usage AConsole cannot attribute, once per agent and session."""
    connection.execute(
        """INSERT INTO usage_sources (agent_kind, provider_session_id, work_session_id, state,
        detail, is_complete, updated_at_epoch_ms) VALUES (?, ?, ?, 'unlinked', ?, 1, ?)
        ON CONFLICT(agent_kind, provider_session_id) DO UPDATE SET detail = excluded.detail,
        updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
        (agent, f"unlinked:{session}", session, detail, _now()),
    ).close()


def save_batch(
    connection: sqlite3.Connection, project: str, source: UsageSource, batch: UsageBatch,
    *, complete: bool, diagnostics: bool = True,
) -> int:
    """Store the events and the position behind them; return how many events were new.

    ``diagnostics`` off (the caching setting) stores no cache diagnostics for them.

    A repeat of a known provider request keeps the first row and its session;
    a repeat with other counters is counted as a conflict of the source. A gap
    kept in the position marks the source ``rotated``.
    """
    inserted = conflicts = 0
    for event in batch.events:
        stored = validated(project, event)
        if insert_event(connection, stored):
            inserted += 1
        elif stored.provider_request_key and _differs(connection, project, stored):
            conflicts += 1
    if diagnostics:
        _ = save_observations(connection, project, batch.events, batch.observations)
    connection.execute(
        """UPDATE usage_sources SET cursor_json = ?, state = ?, detail = ?,
        is_complete = ?, conflicts = conflicts + ?, updated_at_epoch_ms = ?
        WHERE agent_kind = ? AND provider_session_id = ?""",
        (msgspec.json.encode(batch.cursor).decode(), "rotated" if batch.cursor.gap else "read",
         batch.cursor.gap, int(complete), conflicts, _now(),
         source.kind.value, source.provider_session_id),
    ).close()
    return inserted


def _differs(connection: sqlite3.Connection, project: str, event: TokenUsageEvent) -> bool:
    with closing(connection.execute(
        """SELECT fresh_input_tokens, cache_read_tokens, cache_write_tokens, output_tokens
        FROM token_usage_events
        WHERE project_id = ? AND agent_kind = ? AND provider_request_key = ?""",
        (project, event.agent_kind, event.provider_request_key),
    )) as cursor:
        row: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return row is not None and row != (event.fresh_input_tokens, event.cache_read_tokens,
                                       event.cache_write_tokens, event.output_tokens)


def save_failure(
    connection: sqlite3.Connection, source: UsageSource, state: str, detail: str,
) -> None:
    connection.execute(
        """UPDATE usage_sources SET state = ?, detail = ?, updated_at_epoch_ms = ?
        WHERE agent_kind = ? AND provider_session_id = ?""",
        (state, detail, _now(), source.kind.value, source.provider_session_id),
    ).close()


def find_source(
    connection: sqlite3.Connection, kind: UsageLogKind, provider_session: str,
) -> StoredUsageSource | None:
    return next(iter(_load(
        connection, f"{_COLUMNS} WHERE agent_kind = ? AND provider_session_id = ?",
        (kind.value, provider_session))), None)


def unread_sources(connection: sqlite3.Connection) -> tuple[StoredUsageSource, ...]:
    """Bindings whose last read did not follow the exit of their CLI."""
    return tuple(_load(
        connection, f"{_COLUMNS} WHERE is_complete = 0 ORDER BY agent_kind, provider_session_id"))


def claude_sessions(connection: sqlite3.Connection) -> tuple[UsageSource, ...]:
    """Claude's own sessions; the id of a subagent holds a slash."""
    return tuple(item.source for item in _load(
        connection, f"""{_COLUMNS} WHERE agent_kind = ? AND state != 'unlinked'
        AND instr(provider_session_id, '/') = 0""", (UsageLogKind.CLAUDE_TRANSCRIPT.value,)))


def import_legacy(
    connection: sqlite3.Connection, sources: Iterable[UsageLogSource],
) -> None:
    """Take over the Claude transcripts saved in settings; the CLI itself had named them.

    Codex rollouts were guessed there from the folder and the start time, so
    they are not confirmed bindings and stay out.
    """
    for old in sources:
        if old.kind is UsageLogKind.CLAUDE_TRANSCRIPT:
            name = old.path.rsplit("/", 1)[-1].removesuffix(".jsonl")
            connection.execute(
                """INSERT INTO usage_sources (agent_kind, provider_session_id, work_session_id,
                log_path, state, updated_at_epoch_ms) VALUES (?, ?, ?, ?, 'linked', ?)
                ON CONFLICT(agent_kind, provider_session_id) DO NOTHING""",
                (old.kind.value, name, old.session_id, old.path, _now()),
            ).close()


def legacy_sources(
    settings: ProjectRegistryQuery, project: str,
) -> tuple[UsageLogSource, ...]:
    """Bindings written to ``system_settings`` before state revision 0012."""
    prefix = f"{_LEGACY_PREFIX}:{project}:"
    with closing(settings.execute(
        "SELECT value_json FROM system_settings WHERE substr(key, 1, ?) = ? ORDER BY key",
        (len(prefix), prefix),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    found: list[UsageLogSource] = []
    for (value,) in rows:
        if isinstance(value, str):
            try:
                found.extend(_LEGACY.decode(value))
            except msgspec.DecodeError:
                continue
    return tuple(found)


def _load(
    connection: sqlite3.Connection, query: str, params: tuple[str, ...] = (),
) -> list[StoredUsageSource]:
    with closing(connection.execute(query, params)) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    found: list[StoredUsageSource] = []
    for kind, provider, session, path, executable, position, state, detail, complete in rows:
        found.append(StoredUsageSource(
            UsageSource(
                kind=UsageLogKind(str(kind)), provider_session_id=str(provider),
                session_id=str(session), path=None if path is None else str(path),
                executable=None if executable is None else str(executable)),
            _CURSOR.decode(str(position)), str(state), str(detail), complete == 1))
    return found


def _now() -> int:
    return time_ns() // 1_000_000


