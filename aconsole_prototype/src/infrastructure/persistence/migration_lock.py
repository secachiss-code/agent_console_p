"""Serialize project migration inside one daemon.

D04 chooses the project database the current operation opens. Architecture
runs that migration before the project descriptor is published.
``migration_locks[db_path]`` is the critical section for one resolved path;
another file has another key. ``migrate`` reads the stored Alembic revision
and runs ``upgrade`` inside the section. An error leaves the section, so the
next caller reads the revision the migration contour actually kept. DDL
rollback belongs to that contour. D15 calls ``migrate`` before it publishes
the first open project and can pass ``journal`` to observe the order.

Journal events are ``("enter", key, None)``, ``("read", key, revision)``,
and ``("leave", key, None)``. ``key`` is ``str(path.resolve())``. ``revision``
is ``None`` when the file has no Alembic version yet.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import weakref
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeGuard

type MigrationEvent = tuple[str, str, str | None]
_Upgrade = Callable[[Path], Awaitable[None]]


class MigrationLocks:
    """One asyncio lock per resolved database path, per running event loop."""

    def __init__(self) -> None:
        self._guard: threading.Lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def __getitem__(self, db_path: Path) -> asyncio.Lock:
        """Return the lock for ``db_path``. Call this on a running event loop."""
        loop = asyncio.get_running_loop()
        key = _canonical_key(db_path)
        with self._guard:
            locks = self._by_loop.get(loop)
            if locks is None:
                locks = {}
                self._by_loop[loop] = locks
            lock = locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                locks[key] = lock
            return lock


migration_locks = MigrationLocks()


async def migrate(
    db_path: Path,
    *,
    upgrade: _Upgrade | None = None,
    journal: list[MigrationEvent] | None = None,
) -> str | None:
    """Read the stored revision and upgrade ``db_path`` under its path lock.

    The read happens inside the section, before ``upgrade``. The returned
    revision is the one this call observed. On error the lock is released and
    the exception propagates; the next call performs its own read.
    """
    key = _canonical_key(db_path)
    async with migration_locks[db_path]:
        _note(journal, "enter", key, None)
        try:
            revision = _read_revision(db_path)
            _note(journal, "read", key, revision)
            await _run_upgrade(db_path, upgrade)
            return revision
        finally:
            _note(journal, "leave", key, None)


def _canonical_key(db_path: Path) -> str:
    return str(db_path.resolve(strict=False))


def _note(
    journal: list[MigrationEvent] | None,
    phase: str,
    key: str,
    revision: str | None,
) -> None:
    if journal is not None:
        journal.append((phase, key, revision))


async def _run_upgrade(db_path: Path, upgrade: _Upgrade | None) -> None:
    if upgrade is None:
        await _default_upgrade(db_path)
        return
    await upgrade(db_path)


async def _default_upgrade(db_path: Path) -> None:
    from infrastructure.persistence.migrations.state.upgrade import upgrade

    await asyncio.to_thread(upgrade, db_path)


def _read_revision(db_path: Path) -> str | None:
    if not db_path.exists():
        return None
    connection = sqlite3.connect(db_path)
    try:
        if not _has_version_table(connection):
            return None
        return _stored_revision(connection)
    finally:
        connection.close()


def _has_version_table(connection: sqlite3.Connection) -> bool:
    found = _fetchone(
        connection,
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?",
        ("alembic_version",),
    )
    return found is not None


def _stored_revision(connection: sqlite3.Connection) -> str | None:
    cursor = connection.execute("SELECT version_num FROM alembic_version")
    try:
        first: object = cursor.fetchone()  # pyright: ignore[reportAny]
        extra: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if extra is not None:
        raise RuntimeError("alembic_version has more than one revision")
    if first is None:
        return None
    return _revision_id(first)


def _fetchone(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[str, ...],
) -> object:
    cursor = connection.execute(sql, params)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    return raw


def _revision_id(raw: object) -> str:
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], str):
        raise RuntimeError("alembic_version row is not a revision id")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
