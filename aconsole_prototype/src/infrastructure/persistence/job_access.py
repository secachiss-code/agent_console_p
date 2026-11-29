"""Small SQLite access helpers shared by the D22 job operations."""

from __future__ import annotations

import sqlite3
from typing import TypeGuard

from domain.entities.job import Job
from infrastructure.persistence.job_mapper import row_to_job
from infrastructure.persistence.job_sql import SELECT_JOB


def load_job(
    conn: sqlite3.Connection,
    job_id: str,
    project_id: str,
) -> Job | None:
    row = one(conn, SELECT_JOB, (job_id,))
    return None if row is None else row_to_job(row, project_id)


def one(
    conn: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...] | None:
    cursor = conn.execute(sql, parameters)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not _is_row(raw):
        raise sqlite3.IntegrityError("async_jobs row is not a tuple")
    return raw


def begin(conn: sqlite3.Connection) -> bool:
    """Start a writer transaction when the caller does not own one."""
    if conn.in_transaction:
        return False
    conn.execute("BEGIN IMMEDIATE").close()
    return True


def commit(conn: sqlite3.Connection, owned: bool) -> None:
    if not owned:
        return
    try:
        conn.execute("COMMIT").close()
    except BaseException:
        rollback(conn, True)
        raise


def rollback(conn: sqlite3.Connection, owned: bool) -> None:
    if owned and conn.in_transaction:
        conn.execute("ROLLBACK").close()


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = ["begin", "commit", "load_job", "one", "rollback"]
