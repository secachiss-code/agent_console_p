"""The private tmpfs folder and the SQLite file of a project cache, and their removal."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard
from uuid import uuid4

from infrastructure.persistence.cache_filesystem import is_tmpfs
from infrastructure.persistence.cache_unavailable import CacheUnavailable

CAPACITY_BYTES = 64 * 1024 * 1024
PAGE_BYTES = 4096


def is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _scalar(connection: sqlite3.Connection, sql: str) -> object:
    with closing(connection.execute(sql)) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if not is_row(row) or len(row) != 1:
        raise CacheUnavailable("unexpected cache pragma")
    return row[0]


def configure_cache(connection: sqlite3.Connection) -> None:
    _ = connection.execute(f"PRAGMA page_size = {PAGE_BYTES}").close()
    if _scalar(connection, "PRAGMA page_size") != PAGE_BYTES:
        raise CacheUnavailable("unexpected cache page size")
    if _scalar(connection, "PRAGMA journal_mode = MEMORY") != "memory":
        raise CacheUnavailable("cache requires in-memory rollback journal")
    _ = connection.execute("PRAGMA temp_store = MEMORY").close()
    if _scalar(connection, "PRAGMA temp_store") != 2:
        raise CacheUnavailable("cache requires in-memory temp storage")
    limit = CAPACITY_BYTES // PAGE_BYTES
    if _scalar(connection, f"PRAGMA max_page_count = {limit}") != limit:
        raise CacheUnavailable("unexpected cache capacity")
    with closing(connection.execute(
        "CREATE TABLE cache_entries (key TEXT PRIMARY KEY, value BLOB NOT NULL) STRICT"
    )):
        pass
    with closing(connection.execute(
        """CREATE TABLE cache_store (space TEXT NOT NULL, key TEXT NOT NULL,
        value BLOB NOT NULL, size INTEGER NOT NULL, expires_ms INTEGER NOT NULL,
        used_ms INTEGER NOT NULL, PRIMARY KEY (space, key)) STRICT""",
    )):
        pass
    with closing(connection.execute("CREATE INDEX cache_store_used ON cache_store(used_ms)")):
        pass
    connection.commit()


@dataclass(frozen=True, slots=True)
class CacheDirectory:
    parent_fd: int
    fd: int
    name: str


def open_private_tmpfs(runtime_dir: Path) -> CacheDirectory:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    parent_fd = os.open(runtime_dir, flags)
    name: str | None = None
    fd: int | None = None
    try:
        info = os.fstat(parent_fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or not is_tmpfs(parent_fd):
            raise CacheUnavailable("cache runtime directory is unsuitable")
        candidate = "aconsole-cache-" + uuid4().hex
        os.mkdir(candidate, mode=0o700, dir_fd=parent_fd)
        name = candidate
        fd = os.open(name, flags, dir_fd=parent_fd)
        if not is_tmpfs(fd):
            raise CacheUnavailable("cache directory is not on tmpfs")
        return CacheDirectory(parent_fd, fd, name)
    except BaseException:
        try:
            if fd is not None:
                os.close(fd)
            if name is not None:
                os.rmdir(name, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        raise


def release_setup(
    connection: sqlite3.Connection | None, directory: CacheDirectory | None,
) -> None:
    try:
        if connection is not None:
            connection.close()
    finally:
        if directory is not None:
            remove_cache(directory)


def remove_cache(directory: CacheDirectory) -> None:
    try:
        try:
            for name in os.listdir(directory.fd):
                os.unlink(name, dir_fd=directory.fd)
        finally:
            os.close(directory.fd)
        os.rmdir(directory.name, dir_fd=directory.parent_fd)
    finally:
        os.close(directory.parent_fd)
