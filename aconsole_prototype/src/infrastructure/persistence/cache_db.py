from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard
from uuid import uuid4

from infrastructure.persistence.cache_filesystem import is_tmpfs

CAPACITY_BYTES = 64 * 1024 * 1024
PAGE_BYTES = 4096


def open_cache(runtime_dir: Path) -> CacheDb:
    directory: _CacheDirectory | None = None
    connection: sqlite3.Connection | None = None
    try:
        directory = _open_private_tmpfs(runtime_dir)
        fd_path = Path(f"/proc/self/fd/{directory.fd}/cache.db")
        connection = sqlite3.connect(fd_path)
        _configure(connection)
    except (OSError, sqlite3.Error, _CacheUnavailable):
        _release_setup(connection, directory)
        return CacheDb(connection=None, directory=None)
    return CacheDb(connection=connection, directory=directory)


def _row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _scalar(connection: sqlite3.Connection, sql: str) -> object:
    with closing(connection.execute(sql)) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if not _row(row) or len(row) != 1:
        raise _CacheUnavailable("unexpected cache pragma")
    return row[0]


def _configure(connection: sqlite3.Connection) -> None:
    _ = connection.execute(f"PRAGMA page_size = {PAGE_BYTES}").close()
    if _scalar(connection, "PRAGMA page_size") != PAGE_BYTES:
        raise _CacheUnavailable("unexpected cache page size")
    if _scalar(connection, "PRAGMA journal_mode = MEMORY") != "memory":
        raise _CacheUnavailable("cache requires in-memory rollback journal")
    _ = connection.execute("PRAGMA temp_store = MEMORY").close()
    if _scalar(connection, "PRAGMA temp_store") != 2:
        raise _CacheUnavailable("cache requires in-memory temp storage")
    limit = CAPACITY_BYTES // PAGE_BYTES
    if _scalar(connection, f"PRAGMA max_page_count = {limit}") != limit:
        raise _CacheUnavailable("unexpected cache capacity")
    with closing(connection.execute(
        "CREATE TABLE cache_entries (key TEXT PRIMARY KEY, value BLOB NOT NULL) STRICT"
    )):
        pass
    connection.commit()


class CacheDb:
    def __init__(
        self, connection: sqlite3.Connection | None, directory: _CacheDirectory | None,
    ) -> None:
        self._connection: sqlite3.Connection | None = connection
        self._directory: _CacheDirectory | None = directory

    def close(self) -> None:
        connection, directory = self._connection, self._directory
        self._connection, self._directory = None, None
        _release_setup(connection, directory)

    def get(self, key: str) -> bytes | None:
        connection = self._connection
        if connection is None:
            return None
        with closing(connection.execute(
            "SELECT value FROM cache_entries WHERE key = ?", (key,),
        )) as cursor:
            row: object = cursor.fetchone()  # pyright: ignore[reportAny]
        if _row(row) and len(row) == 1 and isinstance(row[0], bytes):
            return row[0]
        return None

    def put(self, key: str, value: bytes) -> bool:
        connection = self._connection
        if connection is None or len(value) > CAPACITY_BYTES:
            return False
        try:
            with connection, closing(connection.execute(
                "INSERT INTO cache_entries VALUES (?, ?) " +
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )):
                pass
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_FULL:
                raise
            return False
        return True


@dataclass(frozen=True, slots=True)
class _CacheDirectory:
    parent_fd: int
    fd: int
    name: str


class _CacheUnavailable(RuntimeError):
    pass


def _open_private_tmpfs(runtime_dir: Path) -> _CacheDirectory:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    parent_fd = os.open(runtime_dir, flags)
    name: str | None = None
    fd: int | None = None
    try:
        info = os.fstat(parent_fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or not is_tmpfs(parent_fd):
            raise _CacheUnavailable("cache runtime directory is unsuitable")
        candidate = "aconsole-cache-" + uuid4().hex
        os.mkdir(candidate, mode=0o700, dir_fd=parent_fd)
        name = candidate
        fd = os.open(name, flags, dir_fd=parent_fd)
        if not is_tmpfs(fd):
            raise _CacheUnavailable("cache directory is not on tmpfs")
        return _CacheDirectory(parent_fd, fd, name)
    except BaseException:
        try:
            if fd is not None:
                os.close(fd)
            if name is not None:
                os.rmdir(name, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        raise


def _release_setup(
    connection: sqlite3.Connection | None, directory: _CacheDirectory | None,
) -> None:
    try:
        if connection is not None:
            connection.close()
    finally:
        if directory is not None:
            _remove_cache(directory)


def _remove_cache(directory: _CacheDirectory) -> None:
    try:
        try:
            for name in os.listdir(directory.fd):
                os.unlink(name, dir_fd=directory.fd)
        finally:
            os.close(directory.fd)
        os.rmdir(directory.name, dir_fd=directory.parent_fd)
    finally:
        os.close(directory.parent_fd)
