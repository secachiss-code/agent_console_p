import sqlite3
from pathlib import Path


def open_project_writer(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        connection.execute("PRAGMA foreign_keys = ON").close()
        cursor = connection.execute("PRAGMA journal_mode = WAL")
        try:
            if cursor.fetchone() != ("wal",):
                raise RuntimeError("project requires WAL")
        finally:
            cursor.close()
    except BaseException:
        connection.close()
        raise
    return connection


def open_project_reader(path: Path) -> sqlite3.Connection:
    if sqlite3.threadsafety != 3:
        raise RuntimeError("read pool requires serialized SQLite")
    connection = sqlite3.connect(
        path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, check_same_thread=False,
    )
    try:
        connection.execute("PRAGMA foreign_keys = ON").close()
    except BaseException:
        connection.close()
        raise
    return connection
