from __future__ import annotations

from collections.abc import Callable
from typing import NoReturn

import sqlcipher3
from alembic import context
from sqlalchemy import create_engine, pool

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

config = context.config


def run_migrations_online() -> None:
    creator = _get_creator()
    engine = create_engine(
        "sqlite://",
        module=sqlcipher3,
        creator=creator,
        poolclass=pool.NullPool,
    )
    try:
        with engine.connect() as connection, connection.begin():
            _ = connection.exec_driver_sql("BEGIN IMMEDIATE")
            context.configure(connection=connection, transactional_ddl=True)
            context.run_migrations()
    finally:
        engine.dispose()


def _get_creator() -> Callable[[], sqlcipher3.Connection]:
    entry: object = config.attributes.get("connection_factory")
    if not callable(entry):
        _fail("settings migration requires a SQLCipher connection factory")

    def connect() -> sqlcipher3.Connection:
        raw: object = entry()
        if not isinstance(raw, sqlcipher3.Connection):
            _fail("settings migration requires SQLCipher")
        return raw

    return connect


def _fail(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message=message,
    )


if context.is_offline_mode():
    _fail("settings migrations run only on a SQLCipher connection")
else:
    run_migrations_online()
