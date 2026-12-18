"""Values of a project cache that may be recomputed: spaces, lifetime, LRU and counters.

They live in ``cache_store`` of the same SQLite file as the markers of
``CacheDb.put`` and share its hard limit. Counters start again with the project.
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing

from infrastructure.persistence.cache_files import CAPACITY_BYTES, PAGE_BYTES, is_row

MAX_VALUE_BYTES = 256 * 1024
DEFAULT_TTL_S = 30 * 60
_RETRIES = 32
_EVICT_BATCH = 4


class CacheSpaces:
    def __init__(self, connection: sqlite3.Connection | None) -> None:
        self.connection: sqlite3.Connection | None = connection
        self._capacity: int = CAPACITY_BYTES
        self.ttl_s: int = DEFAULT_TTL_S
        self._clock: int = 0
        self.counters: dict[str, int] = dict.fromkeys(
            ("hits", "misses", "expired", "evictions", "rejected", "stored", "errors"), 0)

    def store(self, space: str, key: str, value: bytes, ttl_s: int | None = None) -> bool:
        """Keep a value that may be recomputed; ``False``: not kept, and the older value
        of the key is forgotten too, so ``fetch`` never returns what was to be replaced."""
        connection = self.connection
        if connection is None or len(value) > MAX_VALUE_BYTES:
            self.counters["rejected"] += 1
            self._forget(space, key)
            return False
        now = _now_ms()
        life = self.ttl_s if ttl_s is None else ttl_s
        expires = now + life * 1000 if life > 0 else 0
        for _ in range(_RETRIES):
            try:
                with connection, closing(connection.execute(
                    """INSERT INTO cache_store VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(space, key) DO UPDATE SET value = excluded.value,
                    size = excluded.size, expires_ms = excluded.expires_ms,
                    used_ms = excluded.used_ms""",
                    (space, key, value, len(value), expires, self._use()),
                )):
                    pass
            except sqlite3.Error as error:
                if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_FULL:
                    return self._unusable(error)
                if not self._evict(now):
                    break
                continue
            self.counters["stored"] += 1
            return True
        self.counters["rejected"] += 1
        self._forget(space, key)
        return False

    def _forget(self, space: str, key: str) -> None:
        connection = self.connection
        if connection is None:
            return
        try:
            with connection, closing(connection.execute(
                "DELETE FROM cache_store WHERE space = ? AND key = ?", (space, key))):
                pass
        except sqlite3.Error as error:
            _ = self._unusable(error)

    def fetch(self, space: str, key: str) -> bytes | None:
        connection = self.connection
        if connection is None:
            self.counters["misses"] += 1
            return None
        now = _now_ms()
        try:
            with closing(connection.execute(
                "SELECT value, expires_ms FROM cache_store WHERE space = ? AND key = ?",
                (space, key),
            )) as cursor:
                row: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if not is_row(row) or not isinstance(row[0], bytes):
                self.counters["misses"] += 1
                return None
            if isinstance(row[1], int) and 0 < row[1] <= now:
                with connection, closing(connection.execute(
                    "DELETE FROM cache_store WHERE space = ? AND key = ?", (space, key))):
                    pass
                self.counters["expired"] += 1
                self.counters["misses"] += 1
                return None
            with connection, closing(connection.execute(
                "UPDATE cache_store SET used_ms = ? WHERE space = ? AND key = ?",
                (self._use(), space, key))):
                pass
        except sqlite3.Error as error:
            _ = self._unusable(error)
            self.counters["misses"] += 1
            return None
        self.counters["hits"] += 1
        return row[0]

    def clear(self) -> int:
        """Forget every value of both tables; return how many were removed."""
        connection = self.connection
        if connection is None:
            return 0
        try:
            with connection:
                removed = connection.execute("DELETE FROM cache_store").rowcount
                removed += connection.execute("DELETE FROM cache_entries").rowcount
        except sqlite3.Error as error:
            return int(self._unusable(error))
        return removed

    def configure(self, capacity_bytes: int, ttl_s: int) -> int:
        """Set the limit (at most 64 MiB) and default lifetime; return the limit in force."""
        self.ttl_s = max(0, ttl_s)
        connection = self.connection
        target = max(PAGE_BYTES * 16, min(capacity_bytes, CAPACITY_BYTES)) // PAGE_BYTES
        if connection is None:
            self._capacity = target * PAGE_BYTES
            return self._capacity
        try:
            pages: object = connection.execute(  # pyright: ignore[reportAny]
                f"PRAGMA max_page_count = {target}").fetchone()
            if is_row(pages) and isinstance(pages[0], int) and pages[0] > target:
                # The file is already larger: drop expired, then the least recently
                # used values until the rest fits with a margin, compact, try again.
                while self._used_pages() > target * 9 // 10 and self._evict(_now_ms()):
                    pass
                connection.execute("VACUUM").close()
                pages = connection.execute(  # pyright: ignore[reportAny]
                    f"PRAGMA max_page_count = {target}").fetchone()
            if is_row(pages) and isinstance(pages[0], int):
                self._capacity = pages[0] * PAGE_BYTES
        except sqlite3.Error as error:
            _ = self._unusable(error)
        return self._capacity

    def stats(self) -> dict[str, object]:
        """Counters, entries, bytes of stored values and the limit, for the reports."""
        entries = size = 0
        connection = self.connection
        if connection is not None:
            try:
                row: object = connection.execute(  # pyright: ignore[reportAny]
                    "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM cache_store").fetchone()
                if is_row(row) and isinstance(row[0], int) and isinstance(row[1], int):
                    entries, size = row[0], row[1]
            except sqlite3.Error:
                pass
        return {"available": connection is not None, "entries": entries, "bytes": size,
                "capacity": self._capacity, "ttl_s": self.ttl_s, **self.counters}

    def _used_pages(self) -> int:
        connection = self.connection
        if connection is None:
            return 0
        row: object = connection.execute(  # pyright: ignore[reportAny]
            """SELECT (SELECT page_count FROM pragma_page_count())
            - (SELECT freelist_count FROM pragma_freelist_count())""").fetchone()
        return row[0] if is_row(row) and isinstance(row[0], int) else 0

    def _use(self) -> int:
        """An increasing time of use: two uses in one millisecond keep their order."""
        self._clock = max(_now_ms(), self._clock + 1)
        return self._clock

    def _evict(self, now: int) -> bool:
        """Drop expired values, else a batch of the least recently used; ``False``: none left."""
        connection = self.connection
        if connection is None:
            return False
        with connection:
            gone = connection.execute(
                "DELETE FROM cache_store WHERE expires_ms > 0 AND expires_ms <= ?", (now,),
            ).rowcount
            if gone == 0:
                gone = connection.execute(
                    """DELETE FROM cache_store WHERE rowid IN (SELECT rowid FROM cache_store
                    ORDER BY used_ms LIMIT ?)""", (_EVICT_BATCH,)).rowcount
        self.counters["evictions"] += max(gone, 0)
        return gone > 0

    def _unusable(self, error: sqlite3.Error) -> bool:
        """A connection used from another thread or a broken file: a miss, never a crash."""
        if isinstance(error, sqlite3.ProgrammingError | sqlite3.OperationalError):
            self.counters["errors"] += 1
            return False
        raise error


def _now_ms() -> int:
    return time.time_ns() // 1_000_000
