"""Give the free pages of a project database back to the disk.

SQLite keeps deleted pages in the file. ``compact`` runs before the database is
published, while nothing else reads or writes it, and only when there is enough
to gain and room for the second copy SQLite makes.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

_MIN_FREE_BYTES = 32 * 1024 * 1024
_MIN_FREE_SHARE = 0.25
_LOG = logging.getLogger(__name__)


def compact(path: Path) -> bool:
    """Whether the file was made smaller; a failure leaves the database as it was."""
    if not path.is_file() or path.stat().st_size < _MIN_FREE_BYTES:
        return False
    try:
        with closing(sqlite3.connect(path, timeout=1, isolation_level=None)) as connection:
            page, pages, free = (_number(connection, name) for name in (
                "page_size", "page_count", "freelist_count"))
            if free * page < _MIN_FREE_BYTES or free < pages * _MIN_FREE_SHARE:
                return False
            needed = (pages - free) * page * 5 // 4
            for folder in {path.parent, Path(tempfile.gettempdir())}:
                if shutil.disk_usage(folder).free < 2 * needed:
                    return False
            connection.execute("VACUUM").close()
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").close()
    except (sqlite3.Error, OSError) as error:
        _LOG.warning("database %s was not compacted: %s", path, error)
        return False
    return True


def _number(connection: sqlite3.Connection, name: str) -> int:
    with closing(connection.execute(f"PRAGMA {name}")) as cursor:
        row: tuple[int] = cursor.fetchone()  # pyright: ignore[reportAny]
    return row[0]


__all__ = ["compact"]
