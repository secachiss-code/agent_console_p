"""Small helpers shared by the stores of web dialogs. Writers run in the caller's transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from time import time_ns

type Value = str | int


def rows(
    connection: sqlite3.Connection, query: str, values: Sequence[Value] = (),
) -> list[tuple[object, ...]]:
    with closing(connection.execute(query, values)) as cursor:
        return cursor.fetchall()


def cell(connection: sqlite3.Connection, query: str, values: Sequence[Value] = ()) -> object:
    found = rows(connection, query, values)
    return found[0][0] if found else None


def run(connection: sqlite3.Connection, query: str, *values: Value) -> int:
    """Run one statement; the number of rows it changed."""
    with closing(connection.execute(query, values)) as cursor:
        return cursor.rowcount


def now_ms() -> int:
    return time_ns() // 1_000_000
