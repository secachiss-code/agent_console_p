"""Reads over a project's code index for the indexer and the search panel."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from infrastructure.index.file_scanner import FileStamp
from infrastructure.persistence.code_index_store import search_files

_LINES_PER_FILE = 4
_SNIPPET_CHARS = 500


def indexed_stamps(connection: sqlite3.Connection) -> dict[str, FileStamp]:
    """Return the confirmed file generations keyed by project-relative path."""
    with closing(connection.execute("SELECT path, body_hash FROM code_files")) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return {
        str(path): FileStamp(path=str(path), digest=str(digest), size=0)
        for path, digest in rows
    }


def index_counts(connection: sqlite3.Connection) -> tuple[int, int, int | None]:
    """Return ``(files, symbols, last_indexed_epoch_ms)`` for the project index."""
    with closing(connection.execute(
        "SELECT COUNT(*), MAX(last_indexed_epoch_ms) FROM code_files",
    )) as cursor:
        files_row: tuple[object, ...] = cursor.fetchone()  # pyright: ignore[reportAny]
    with closing(connection.execute("SELECT COUNT(*) FROM code_symbols")) as cursor:
        symbols_row: tuple[object, ...] = cursor.fetchone()  # pyright: ignore[reportAny]
    files, stamp = files_row
    return _int(files), _int(symbols_row[0]), None if stamp is None else _int(stamp)


def line_hits(
    connection: sqlite3.Connection, project_id: str, query: str, limit: int = 100,
) -> tuple[dict[str, object], ...]:
    """Search the full-text index and return matching lines with their symbol."""
    expression = '"' + query.replace('"', '""') + '"'
    needle = query.casefold()
    hits: list[dict[str, object]] = []
    for found in search_files(connection, project_id, expression, limit=100):
        lines = found.content_snippet.splitlines()
        matched = [number for number, text in enumerate(lines, 1) if needle in text.casefold()]
        for number in matched[:_LINES_PER_FILE] or [1]:
            hits.append({
                "project_id": project_id, "path": found.path, "line": number,
                "content_snippet": (lines[number - 1] if lines else "")[:_SNIPPET_CHARS],
                "symbol_name": _enclosing_symbol(connection, found.path, number),
            })
            if len(hits) >= limit:
                return tuple(hits)
    return tuple(hits)


def _enclosing_symbol(connection: sqlite3.Connection, path: str, line: int) -> str:
    with closing(connection.execute(
        """SELECT name FROM code_symbols WHERE file_path = ? AND kind != 'import'
        AND line_start <= ? AND line_end >= ?
        ORDER BY line_end - line_start, line_start LIMIT 1""",
        (path, line, line),
    )) as cursor:
        row: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return "" if row is None else str(row[0])


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0
