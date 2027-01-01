"""Open the encrypted settings database.

The key is the D01 result of ``keyring.get_password("aconsole", "settings-db")``.
A missing key stops before the file appears. SQLCipher must answer
``PRAGMA cipher_version`` on a throwaway connection before that path is opened.
The key is applied next and is never copied into an error.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn, TypeGuard

import sqlcipher3

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.private_files import private_database

_Connector = Callable[[str], sqlite3.Connection]


def open_settings_connection(
    path: Path,
    key: str | None,
    *,
    connect: _Connector | None = None,
) -> sqlite3.Connection:
    """Return a writable settings connection, or raise before touching ``path``."""
    secret, opener = _require_key(key), connect or sqlcipher3.connect
    _require_sqlcipher(opener, secret)
    existed = path.exists()
    connection = _connect_target(opener, path, secret, existed)
    try:
        _prepare(connection, path, secret, existed)
    except Exception:
        _close_quietly(connection)
        if not existed:
            _remove_created(path)
        raise
    return connection


def _require_key(key: str | None) -> str:
    if not key:
        _fail(
            AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message="Settings key is missing",
            ),
            None,
            "",
        )
    if "\x00" in key:
        _fail(
            AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message="Settings key contains NUL",
            ),
            None,
            key,
        )
    return key


def _require_sqlcipher(opener: _Connector, key: str) -> None:
    try:
        probe = opener(":memory:")
    except Exception as exc:
        _fail(_cipher_error(), exc, key)
    try:
        version = _cipher_label(probe)
        if version is None or not isinstance(probe, sqlcipher3.Connection):
            _fail(_cipher_error(), None, key)
    finally:
        _close_quietly(probe)


def _connect_target(
    opener: _Connector,
    path: Path,
    key: str,
    existed: bool,
) -> sqlite3.Connection:
    try:
        return opener(str(path))
    except Exception as exc:
        if not existed:
            _remove_created(path)
        _fail(_open_error(), exc, key)


def _prepare(connection: sqlite3.Connection, path: Path, key: str, existed: bool) -> None:
    private_database(path)
    _apply_key(connection, key)
    _read_catalog(connection, key)
    if existed and path.stat().st_size > 0:
        return
    # A zero-byte file accepts any key. The first write stores the cipher header
    # and leaves the schema for the settings migration.
    try:
        _ = connection.execute("PRAGMA user_version = 0")
    except Exception as exc:
        _fail(_read_error(), exc, key)
    if path.stat().st_size == 0:
        _fail(_read_error(), None, key)


def _apply_key(connection: sqlite3.Connection, key: str) -> None:
    if not isinstance(connection, sqlcipher3.Connection):
        _fail(_cipher_error(), None, key)
    try:
        connection.set_key(key)
    except Exception as exc:
        _fail(_read_error(), exc, key)


def _read_catalog(connection: sqlite3.Connection, key: str) -> None:
    try:
        row = _fetch_one(connection, "SELECT count(*) FROM sqlite_master")
    except Exception as exc:
        _fail(_read_error(), exc, key)
    if row is None or len(row) == 0 or not isinstance(row[0], int):
        _fail(_read_error(), None, key)


def _cipher_label(connection: sqlite3.Connection) -> str | None:
    row = _fetch_one(connection, "PRAGMA cipher_version")
    if row is None or len(row) == 0 or not isinstance(row[0], str):
        return None
    text = row[0].strip()
    return text or None


def _fetch_one(connection: sqlite3.Connection, sql: str) -> tuple[object, ...] | None:
    raw: object = connection.execute(sql).fetchone()  # pyright: ignore[reportAny]
    if raw is None or not _is_row(raw):
        return None
    return raw


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _cipher_error() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="Settings database requires SQLCipher",
        hint="Open settings with the SQLCipher backend",
    )


def _open_error() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="Settings database could not be opened",
    )


def _read_error() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.SECURITY,
        message="Settings database could not be read",
        hint="The settings key was rejected",
    )


def _fail(error: AconsoleError, cause: BaseException | None, secret: str) -> NoReturn:
    if cause is None or _mentions_secret(cause, secret):
        raise error from None
    raise error from cause


def _mentions_secret(exc: BaseException, secret: str) -> bool:
    return secret != "" and secret in f"{exc} {exc!r}"


def _close_quietly(connection: sqlite3.Connection) -> None:
    try:
        connection.close()
    except Exception:
        return


def _remove_created(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        try:
            candidate.unlink()
        except OSError:
            continue
