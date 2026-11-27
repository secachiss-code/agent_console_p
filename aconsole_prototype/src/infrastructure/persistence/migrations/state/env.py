"""Open ``state.db`` and run the Alembic revision chain.

``upgrade.py`` builds the Config, sets ``script_location`` to this directory,
and passes the database path as ``state_db_path``. This script connects with
foreign keys and WAL, then applies the pending revisions.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn, TypeGuard

from alembic import context
from sqlalchemy import create_engine, event, pool
from sqlalchemy.engine import URL

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

config = context.config


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    if url is None:
        _fail("state.db path is not configured")
    context.configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    path = _db_path()
    engine = create_engine(
        URL.create("sqlite", database=path),
        poolclass=pool.NullPool,
    )
    _ = event.listen(engine, "connect", _enable_project_pragmas)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


def _db_path() -> str:
    raw = config.get_main_option("state_db_path")
    if raw is None or raw == "":
        _fail("state.db path is not configured")
    return raw


def _enable_project_pragmas(dbapi_connection: object, _record: object) -> None:
    if not isinstance(dbapi_connection, sqlite3.Connection):
        _fail("state.db connection is not sqlite3")
    _ = _exec(dbapi_connection, "PRAGMA foreign_keys = ON")
    mode = _exec(dbapi_connection, "PRAGMA journal_mode = WAL")
    if _exec(dbapi_connection, "PRAGMA foreign_keys") != 1:
        _fail("state.db did not enable foreign keys")
    if mode != "wal":
        _fail("state.db did not enable WAL")


def _exec(connection: sqlite3.Connection, sql: str) -> object:
    cursor = connection.execute(sql)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    return _cell(raw)


def _cell(raw: object) -> object:
    if not _is_row(raw) or len(raw) == 0:
        return None
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _fail(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message=message,
    )


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
