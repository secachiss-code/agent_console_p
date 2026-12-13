"""One accepted write and the transaction around it."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WriterJob:
    name: str
    run: Callable[[sqlite3.Connection], None]
    succeed: Callable[[], None]
    fail: Callable[[BaseException], None]


def run_transaction(
    connection: sqlite3.Connection, job: WriterJob, committed: Callable[[], None],
) -> None:
    try:
        connection.execute("BEGIN IMMEDIATE").close()
        job.run(connection)
        connection.execute("COMMIT").close()
    except BaseException as error:
        try:
            if connection.in_transaction:
                connection.execute("ROLLBACK").close()
        except sqlite3.Error as rollback_error:
            job.fail(error)
            raise RuntimeError("writer rollback failed") from rollback_error
        job.fail(error)
        if not isinstance(error, Exception):
            raise
        return
    committed()
    job.succeed()
