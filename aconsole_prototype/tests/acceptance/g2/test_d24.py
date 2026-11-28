from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import TypeGuard

import pytest

from infrastructure.persistence.migration_lock import MigrationEvent, migrate, migration_locks

_INITIAL = "0001"
_KEPT = "0002"
_DROPPED = "0009"
_ADVANCED = "0003"
_OTHER_REVISION = "0004"


def test_second_upgrade_reads_the_revision_left_after_rollback(tmp_path: Path) -> None:
    asyncio.run(_second_reads_saved_revision(tmp_path))


async def _second_reads_saved_revision(tmp_path: Path) -> None:
    database = tmp_path / "proj" / "state.db"
    _create_revision(database, _INITIAL)
    link = tmp_path / "by-link"
    link.symlink_to(database.parent, target_is_directory=True)
    alias = link / "state.db"
    other = tmp_path / "other" / "state.db"
    _create_revision(other, _OTHER_REVISION)
    same_key = str(database.resolve())
    other_key = str(other.resolve())
    assert same_key == str(alias.resolve())
    assert database != alias
    assert same_key != other_key

    hold = asyncio.Event()
    entered = asyncio.Event()
    second_inside = asyncio.Event()
    second_hold = asyncio.Event()
    journal: list[MigrationEvent] = []
    failure = RuntimeError("migration failed")
    same_calls = 0

    async def upgrade(path: Path) -> None:
        nonlocal same_calls
        key = str(path.resolve())
        if key == other_key:
            return
        if key != same_key:
            raise AssertionError(f"unexpected database {key}")
        same_calls += 1
        if same_calls == 1:
            entered.set()
            _ = await hold.wait()
            # The contour commits 0002, then rolls back an uncommitted 0009.
            _change_revision(path, _KEPT, commit=True)
            _change_revision(path, _DROPPED, commit=False)
            raise failure
        second_inside.set()
        _ = await second_hold.wait()
        _change_revision(path, _ADVANCED, commit=True)

    first = asyncio.create_task(migrate(database, upgrade=upgrade, journal=journal))
    _ = await asyncio.wait_for(entered.wait(), timeout=5)
    assert _stored_revision(database) == _INITIAL
    assert migration_locks[database] is migration_locks[alias]
    assert migration_locks[database] is not migration_locks[other]

    second = asyncio.create_task(migrate(alias, upgrade=upgrade, journal=journal))
    await _wait_until_blocked(migration_locks[database], journal)
    assert _count(journal, same_key, "enter") == 1
    assert _count(journal, same_key, "leave") == 0
    assert not second.done()

    other_revision = await asyncio.wait_for(
        migrate(other, upgrade=upgrade, journal=journal),
        timeout=5,
    )
    assert other_revision == _OTHER_REVISION
    assert _count(journal, same_key, "enter") == 1
    assert _count(journal, same_key, "leave") == 0
    assert _phases(journal, other_key) == ["enter", "read", "leave"]

    hold.set()
    with pytest.raises(RuntimeError, match="migration failed") as caught:
        await first
    assert caught.value is failure

    _ = await asyncio.wait_for(second_inside.wait(), timeout=5)
    remained = _stored_revision(database)
    assert remained == _KEPT
    assert _reads(journal, same_key) == [_INITIAL, remained]

    second_hold.set()
    assert await second == remained
    assert _stored_revision(database) == _ADVANCED
    assert journal == [
        ("enter", same_key, None),
        ("read", same_key, _INITIAL),
        ("enter", other_key, None),
        ("read", other_key, _OTHER_REVISION),
        ("leave", other_key, None),
        ("leave", same_key, None),
        ("enter", same_key, None),
        ("read", same_key, _KEPT),
        ("leave", same_key, None),
    ]


async def _wait_until_blocked(lock: asyncio.Lock, journal: list[MigrationEvent]) -> None:
    for _ in range(100):
        if "waiters:" in repr(lock):
            return
        await asyncio.sleep(0)
    raise AssertionError(f"second upgrade did not block; journal={journal}")


def _create_revision(path: Path, revision: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.isolation_level = None
    try:
        _ = connection.execute("BEGIN")
        _ = connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        _ = connection.execute(
            "INSERT INTO alembic_version (version_num) VALUES (?)",
            (revision,),
        )
        _ = connection.execute("COMMIT")
    finally:
        connection.close()


def _change_revision(path: Path, revision: str, *, commit: bool) -> None:
    connection = sqlite3.connect(path)
    connection.isolation_level = None
    try:
        _ = connection.execute("BEGIN")
        _ = connection.execute(
            "UPDATE alembic_version SET version_num = ?",
            (revision,),
        )
        _ = connection.execute("COMMIT" if commit else "ROLLBACK")
    finally:
        connection.close()


def _stored_revision(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute("SELECT version_num FROM alembic_version")
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], str):
        raise AssertionError("stored revision is missing")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _count(journal: list[MigrationEvent], key: str, phase: str) -> int:
    return sum(1 for item_phase, item_key, _ in journal if item_phase == phase and item_key == key)


def _phases(journal: list[MigrationEvent], key: str) -> list[str]:
    return [phase for phase, item_key, _ in journal if item_key == key]


def _reads(journal: list[MigrationEvent], key: str) -> list[str | None]:
    return [
        revision
        for phase, item_key, revision in journal
        if phase == "read" and item_key == key
    ]
