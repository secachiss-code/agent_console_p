"""Which texts the search index keeps, and how to forget the ones it should not.

Large data files (JSON, XML, tables) made most of a project database and are of
no use to a search of code. Their record and facts stay, only the text goes.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing

MAX_DATA_TEXT = 64 * 1024
_DATA = (".json", ".jsonl", ".ndjson", ".geojson", ".xml", ".csv", ".tsv")


def keeps_text(path: str, size: int) -> bool:
    return size <= MAX_DATA_TEXT or not path.lower().endswith(_DATA)


def forget_texts(connection: sqlite3.Connection, paths: Sequence[str], for_s: float) -> int:
    """Empty the search text of ``paths`` for about ``for_s``; return how many were looked at."""
    end = time.monotonic() + for_s
    for count, path in enumerate(paths, start=1):
        for rowid in _by_path(connection, "rowid", path, "AND content_snippet != ''"):
            connection.execute("DELETE FROM files_fts WHERE rowid = ?", (rowid,)).close()
            connection.execute("INSERT INTO files_fts (rowid, path, content_snippet) "
                               + "VALUES (?, ?, '')", (rowid, path)).close()
        if time.monotonic() >= end:
            return count
    return len(paths)


def stored_text(connection: sqlite3.Connection, path: str) -> str | None:
    """The indexed text of one file, or ``None`` when the index has no such file."""
    rows = _by_path(connection, "content_snippet", path)
    return str(rows[0]) if rows else None


def _by_path(
    connection: sqlite3.Connection, column: str, path: str, more: str = "",
) -> list[object]:
    """FTS5 finds a path by its words; comparing the column alone reads every text."""
    sql, values = f"SELECT {column} FROM files_fts WHERE path = ? {more}", (path,)
    if any(character.isalnum() for character in path):
        phrase = path.replace('"', '""')
        sql, values = f"{sql} AND files_fts MATCH ?", (path, f'path : "{phrase}"')
    with closing(connection.execute(sql, values)) as cursor:
        rows: list[tuple[object]] = cursor.fetchall()
    return [row[0] for row in rows]


__all__ = ["MAX_DATA_TEXT", "forget_texts", "keeps_text", "stored_text"]
