"""The saved file inventory and the two counters of the project state.

``revision`` names one published inventory. ``state_seq`` also grows when a
check result, a target or a baseline changes, so a reader can tell whether the
answer it holds is older than another one.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from time import time_ns

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState


def counters(connection: sqlite3.Connection) -> tuple[int, int]:
    """Return ``(revision, state_seq)``."""
    with closing(connection.execute(
        "SELECT revision, state_seq FROM project_revision WHERE id = 1",
    )) as cursor:
        rows: list[tuple[int, int]] = cursor.fetchall()
    return rows[0]


def bump(connection: sqlite3.Connection, *, inventory: bool = False) -> tuple[int, int]:
    """Count one visible change in the caller's transaction and return the counters."""
    connection.execute(
        """UPDATE project_revision SET revision = revision + ?, state_seq = state_seq + 1,
        updated_at_epoch_ms = ? WHERE id = 1""", (int(inventory), time_ns() // 1_000_000),
    ).close()
    return counters(connection)


def load_inventory(connection: sqlite3.Connection) -> dict[str, FileRecord]:
    with closing(connection.execute(
        "SELECT path, digest, size, state, error FROM file_inventory ORDER BY path",
    )) as cursor:
        rows: list[tuple[str, str, int, str, str]] = cursor.fetchall()
    return {path: FileRecord(path, digest, size, FileState(state), error)
            for path, digest, size, state, error in rows}


def begin_changes(connection: sqlite3.Connection) -> int:
    """Mark the index as unfinished until ``publish`` and return the coming revision."""
    connection.execute("UPDATE project_revision SET unfinished = 1 WHERE id = 1").close()
    return bump(connection)[0] + 1


def unfinished(connection: sqlite3.Connection) -> bool:
    """Whether files were saved after the last published revision."""
    with closing(connection.execute(
        "SELECT unfinished FROM project_revision WHERE id = 1")) as cursor:
        rows: list[tuple[int]] = cursor.fetchall()
    return rows[0][0] == 1


def publish(connection: sqlite3.Connection) -> int:
    """Give everything saved since the last revision the next number."""
    connection.execute("UPDATE project_revision SET unfinished = 0 WHERE id = 1").close()
    return bump(connection, inventory=True)[0]


def save_record(connection: sqlite3.Connection, item: FileRecord, revision: int) -> None:
    connection.execute(
        """INSERT INTO file_inventory (path, digest, size, state, error, revision)
        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET digest = excluded.digest,
        size = excluded.size, state = excluded.state, error = excluded.error,
        revision = excluded.revision""",
        (item.path, item.digest, item.size, item.state.value, item.error, revision)).close()


def delete_record(connection: sqlite3.Connection, path: str) -> None:
    connection.execute("DELETE FROM file_inventory WHERE path = ?", (path,)).close()


def outdated_paths(connection: sqlite3.Connection) -> frozenset[str]:
    """Files whose saved symbols and text belong to earlier bytes."""
    with closing(connection.execute(
        """SELECT path FROM file_inventory JOIN code_files USING (path)
        WHERE digest != body_hash""",
    )) as cursor:
        rows: list[tuple[str]] = cursor.fetchall()
    return frozenset(path for (path,) in rows)
