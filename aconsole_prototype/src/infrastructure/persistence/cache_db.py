"""The bounded temporary cache of one open project (D14), on a private tmpfs.

Two tables share the SQLite file and its hard limit of ``CAPACITY_BYTES``:

* ``cache_entries``: ``put``/``get`` of values that must stay until the project
  closes (delivery markers). A full cache refuses them.
* ``cache_store``: ``store``/``fetch`` of values that may be recomputed:
  snapshots and serialized answers, each in its own space, with a lifetime
  (``ttl_s``, 0: until the project closes) and the time of its last use. When
  the file is full, expired values go first, then the least recently used
  ones, and the write is tried again a bounded number of times; a value that
  still does not fit is a safe miss. A value larger than ``MAX_VALUE_BYTES``
  is never stored.

Counters (hits, misses, expired, evictions, rejected) live with the object and
start again with the project. There is no disk fallback: without a safe tmpfs
every read is a miss and the caller computes the value again.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from infrastructure.persistence.cache_files import (
    CAPACITY_BYTES,
    PAGE_BYTES,
    CacheDirectory,
    configure_cache,
    is_row,
    open_private_tmpfs,
    release_setup,
)
from infrastructure.persistence.cache_spaces import DEFAULT_TTL_S, MAX_VALUE_BYTES, CacheSpaces
from infrastructure.persistence.cache_unavailable import CacheUnavailable

__all__ = ["CAPACITY_BYTES", "DEFAULT_TTL_S", "MAX_VALUE_BYTES", "PAGE_BYTES", "CacheDb",
           "open_cache"]



def open_cache(runtime_dir: Path) -> CacheDb:
    directory: CacheDirectory | None = None
    connection: sqlite3.Connection | None = None
    try:
        directory = open_private_tmpfs(runtime_dir)
        fd_path = Path(f"/proc/self/fd/{directory.fd}/cache.db")
        connection = sqlite3.connect(fd_path)
        configure_cache(connection)
    except (OSError, sqlite3.Error, CacheUnavailable):
        release_setup(connection, directory)
        return CacheDb(connection=None, directory=None)
    return CacheDb(connection=connection, directory=directory)


class CacheDb:
    def __init__(
        self, connection: sqlite3.Connection | None, directory: CacheDirectory | None,
    ) -> None:
        self._connection: sqlite3.Connection | None = connection
        self._directory: CacheDirectory | None = directory
        self.spaces: CacheSpaces = CacheSpaces(connection)
        """Values that may be recomputed: ``store``, ``fetch``, ``clear``, ``stats``."""

    @property
    def available(self) -> bool:
        return self._connection is not None

    def store(self, space: str, key: str, value: bytes, ttl_s: int | None = None) -> bool:
        return self.spaces.store(space, key, value, ttl_s)

    def fetch(self, space: str, key: str) -> bytes | None:
        return self.spaces.fetch(space, key)

    def clear(self) -> int:
        return self.spaces.clear()

    def configure(self, capacity_bytes: int, ttl_s: int) -> int:
        return self.spaces.configure(capacity_bytes, ttl_s)

    def stats(self) -> dict[str, object]:
        return self.spaces.stats()

    def close(self) -> None:
        connection, directory = self._connection, self._directory
        self._connection, self._directory = None, None
        self.spaces.connection = None
        release_setup(connection, directory)

    def get(self, key: str) -> bytes | None:
        connection = self._connection
        if connection is None:
            return None
        with closing(connection.execute(
            "SELECT value FROM cache_entries WHERE key = ?", (key,),
        )) as cursor:
            row: object = cursor.fetchone()  # pyright: ignore[reportAny]
        if is_row(row) and len(row) == 1 and isinstance(row[0], bytes):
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
