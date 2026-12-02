"""Hold one migrated settings connection on its owning thread.

``migrated_settings`` creates, uses, and closes a SQLCipher connection on one
thread. E0 keeps that whole lifetime open and checks the owner on every access
and on close. A refused start therefore has exactly one place to release it.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

import sqlcipher3

from bootstrap.app_config import ReadPassword
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type ExitCallback = Callable[[], object]
type SettingsConnection = sqlite3.Connection | sqlcipher3.Connection


class SettingsLease:
    """One open settings connection with a recorded owner thread."""

    def __init__(
        self,
        connection: SettingsConnection,
        exit_callback: ExitCallback,
        owner_thread: int,
        path: Path | None,
    ) -> None:
        self._connection: SettingsConnection | None = connection
        self._exit_callback: ExitCallback | None = exit_callback
        self._owner_thread: int = owner_thread
        self._path: Path | None = path

    @classmethod
    def open(cls, path: Path, read_password: ReadPassword | None = None) -> SettingsLease:
        """Open and migrate ``path`` on the current thread."""
        from infrastructure.persistence.migrations.settings import migrated_settings

        manager = migrated_settings(path, read_password=read_password)
        connection = manager.__enter__()
        return cls(
            connection,
            lambda: manager.__exit__(None, None, None),
            threading.get_ident(),
            path,
        )

    @classmethod
    def adopt_manager(cls, manager: object, *extra: object) -> SettingsLease:
        """Adopt an already created context manager, used by the legacy entry."""
        enter = getattr(manager, "__enter__", None)
        exit_now = getattr(manager, "__exit__", None)
        if not callable(enter) or not callable(exit_now):
            raise TypeError("settings source is not a context manager")
        connection = enter(*extra)
        if not isinstance(connection, (sqlite3.Connection, sqlcipher3.Connection)):
            raise TypeError("settings context manager did not return a connection")
        return cls(
            connection,
            lambda: exit_now(None, None, None),
            threading.get_ident(),
            None,
        )

    @classmethod
    def adopt_connection(cls, connection: SettingsConnection) -> SettingsLease:
        """Own one already opened connection and close it on this thread."""
        return cls(connection, connection.close, threading.get_ident(), None)

    @property
    def connection(self) -> SettingsConnection:
        """Return the connection only on the thread that opened it."""
        self._require_owner()
        if self._connection is None:
            raise _closed_error()
        return self._connection

    @property
    def owner_thread(self) -> int:
        return self._owner_thread

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def closed(self) -> bool:
        return self._connection is None

    def close(self) -> None:
        """Close exactly once, on the owner thread. A repeat is a no-op."""
        if self._connection is None:
            return
        self._require_owner()
        exit_callback = self._exit_callback
        self._connection = None
        self._exit_callback = None
        if exit_callback is not None:
            _ = exit_callback()

    def _require_owner(self) -> None:
        if threading.get_ident() != self._owner_thread:
            raise AconsoleError(
                code=ErrorCode.POLICY_UNSUPPORTED,
                category=ErrorCategory.INFRA,
                message="Settings connection was touched outside its owning thread",
                hint="Open, use, and close settings on one thread",
                details={"check": "settings_affinity"},
            )


def _closed_error() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.SERVER_BUSY,
        category=ErrorCategory.INFRA,
        message="Settings connection is already closed",
        details={"check": "settings_closed"},
    )


__all__ = ["SettingsConnection", "SettingsLease"]
