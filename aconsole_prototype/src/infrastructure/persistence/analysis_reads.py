"""Read the current findings, the runs and one file of the project state."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing

import msgspec

from contracts.project_state_dto import LinkItem, SymbolItem
from domain.analysis.analysis_dto import Finding, LocatedFinding, Measurement, Run
from domain.analysis.analysis_enums import CheckKind, CheckTrigger, RunState
from domain.quality.finding_enums import FindingSeverity
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

_MEASUREMENT = msgspec.json.Decoder(Measurement)


def consistent[T](pool: SqliteReadPool, load: Callable[[sqlite3.Connection], T]) -> T:
    """Run every query of ``load`` against one snapshot of the database."""
    with pool.connection() as connection:
        connection.execute("BEGIN").close()
        try:
            return load(connection)
        finally:
            connection.execute("ROLLBACK").close()


def current_findings(connection: sqlite3.Connection) -> tuple[LocatedFinding, ...]:
    """Findings whose report was made from the newest bytes of its scope."""
    with closing(connection.execute(
        """SELECT extension_id, check_id, scope, tool_key, rule, severity, path, line, col,
        message, fingerprint FROM analysis_targets JOIN analysis_findings USING (input_key)
        WHERE state = 'fresh' ORDER BY path, line, col, rule, extension_id, check_id, ordinal""",
    )) as cursor:
        rows: list[tuple[str, str, str, str, str, str, str, int, int, str, str]] = (
            cursor.fetchall())
    return tuple(LocatedFinding(
        extension, check, scope, tool,
        Finding(rule, FindingSeverity(severity), path, line, column, message, fingerprint))
        for extension, check, scope, tool, rule, severity, path, line, column, message,
        fingerprint in rows)


def recent_runs(connection: sqlite3.Connection, limit: int) -> tuple[Run, ...]:
    """The newest runs, with every run that a failed target still points at."""
    with closing(connection.execute(
        """SELECT run_id, extension_id, check_id, kind, package_sha256, revision, trigger_kind,
        state, files, started_at_epoch_ms, finished_at_epoch_ms, reason, measurement_json
        FROM analysis_runs WHERE run_id IN (SELECT run_id FROM analysis_runs
            ORDER BY started_at_epoch_ms DESC, rowid DESC LIMIT ?)
        OR run_id IN (SELECT run_id FROM analysis_targets WHERE state = 'failed')
        ORDER BY started_at_epoch_ms DESC, rowid DESC""", (limit,),
    )) as cursor:
        rows: list[tuple[str, str, str, str, str, int, str, str, int, int, int | None, str,
                         str | None]] = cursor.fetchall()
    return tuple(Run(
        ident, extension, check, CheckKind(kind), package, revision, CheckTrigger(trigger),
        RunState(state), files, started, finished, reason,
        None if measured is None else _MEASUREMENT.decode(measured))
        for ident, extension, check, kind, package, revision, trigger, state, files, started,
        finished, reason, measured in rows)


def file_symbols(connection: sqlite3.Connection, path: str) -> tuple[SymbolItem, ...]:
    """Symbols of the last parsed version of ``path``."""
    with closing(connection.execute(
        """SELECT name, kind, line_start, line_end FROM code_symbols
        WHERE file_path = ? AND kind != 'import' ORDER BY line_start, name""", (path,),
    )) as cursor:
        rows: list[tuple[str, str, int, int]] = cursor.fetchall()
    return tuple(SymbolItem(name=name, kind=kind, line_start=start, line_end=end)
                 for name, kind, start, end in rows)


def file_links(connection: sqlite3.Connection, path: str) -> tuple[LinkItem, ...]:
    """Files that ``path`` refers to (``out``) and files that refer to it (``in``)."""
    with closing(connection.execute(
        """SELECT DISTINCT 'out', edge.kind, there.file_path FROM code_symbols AS here
        JOIN code_edges AS edge ON edge.src_symbol_id = here.symbol_id
        JOIN code_symbols AS there ON there.symbol_id = edge.dst_symbol_id
        WHERE here.file_path = ?1 AND there.file_path != ?1
        UNION SELECT DISTINCT 'in', edge.kind, there.file_path FROM code_symbols AS here
        JOIN code_edges AS edge ON edge.dst_symbol_id = here.symbol_id
        JOIN code_symbols AS there ON there.symbol_id = edge.src_symbol_id
        WHERE here.file_path = ?1 AND there.file_path != ?1 ORDER BY 1, 3, 2""", (path,),
    )) as cursor:
        rows: list[tuple[str, str, str]] = cursor.fetchall()
    return tuple(LinkItem(direction=direction, kind=kind, path=other)
                 for direction, kind, other in rows)
