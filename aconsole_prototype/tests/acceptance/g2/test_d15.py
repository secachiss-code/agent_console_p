"""D15: the first open of a project is single-flight and published as a whole.

The test drives one registry with two real state databases (A and B), then a
third id (C) whose read-pool factory fails once. Migration, writer, read-pool,
and cache factories are wrapped only to count real constructions.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard

import pytest

from infrastructure.persistence.cache_db import open_cache
from infrastructure.persistence.migration_lock import migrate
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT_IDS = ("A", "B", "C")
_FAILED_SECOND_RESOURCE = "read pool refused for the failure fixture"


@pytest.mark.thread_unsafe
def test_two_opens_share_one_writer_and_a_failed_build_is_rolled_back(
    tmp_path: Path,
) -> None:
    asyncio.run(_single_flight_and_rollback(tmp_path))


@pytest.mark.thread_unsafe
def test_open_during_close_waits_for_the_next_generation(tmp_path: Path) -> None:
    asyncio.run(_open_during_close(tmp_path))


async def _open_during_close(tmp_path: Path) -> None:
    state_path = _databases(tmp_path)["A"]
    runtime_dir = _runtime_dir(tmp_path)
    registry = ProjectDbRegistry(lambda _project_id: state_path, runtime_dir)
    first = await registry.open("A")
    started = threading.Event()
    release = threading.Event()

    def blocked_write(connection: sqlite3.Connection) -> int:
        started.set()
        if not release.wait(10):
            raise RuntimeError("blocked write was not released")
        return _scalar(connection, "SELECT 1")

    queued = first.writer.submit(blocked_write)
    assert await asyncio.to_thread(started.wait, 10)
    try:
        closing = asyncio.create_task(registry.close("A"))
        await _until(first.writer.stopped_accepting)
        opening = asyncio.create_task(registry.open("A"))
        await asyncio.sleep(0.05)
        assert not closing.done()
        assert not opening.done()

        release.set()
        await asyncio.wait_for(closing, timeout=10)
        second = await asyncio.wait_for(opening, timeout=10)
        assert await asyncio.wait_for(queued, timeout=10) == 1
        assert second is not first
        assert second.generation > first.generation
        assert first.writer.stopped_accepting()
        await _assert_writer_alive(second)
        await registry.close("A")
    finally:
        release.set()
        await registry.close("A")
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _single_flight_and_rollback(tmp_path: Path) -> None:
    databases = _databases(tmp_path)
    by_path = {path: project_id for project_id, path in databases.items()}
    runtime_dir = _runtime_dir(tmp_path)
    migrations: dict[str, int] = {}
    writers: dict[str, list[SqliteWriterThread]] = {item: [] for item in _PROJECT_IDS}
    pools: dict[str, list[SqliteReadPool]] = {item: [] for item in _PROJECT_IDS}
    first_migration_entered = asyncio.Event()
    release_first_migration = asyncio.Event()
    fail_c_pool = True

    async def counted_migration(path: Path) -> str | None:
        project_id = by_path[path]
        migrations[project_id] = migrations.get(project_id, 0) + 1
        if project_id == "A" and migrations[project_id] == 1:
            first_migration_entered.set()
            _ = await release_first_migration.wait()
        return await migrate(path)

    def counted_writer(path: Path) -> SqliteWriterThread:
        writer = SqliteWriterThread(path, connect=open_project_writer)
        writers[by_path[path]].append(writer)
        return writer

    def counted_pool(path: Path) -> SqliteReadPool:
        nonlocal fail_c_pool
        project_id = by_path[path]
        if project_id == "C" and fail_c_pool:
            fail_c_pool = False
            raise RuntimeError(_FAILED_SECOND_RESOURCE)
        pool = SqliteReadPool(path, size=2, connect=open_project_reader)
        pools[project_id].append(pool)
        return pool

    registry = ProjectDbRegistry(
        databases.__getitem__,
        runtime_dir,
        migration=counted_migration,
        writer_factory=counted_writer,
        read_pool_factory=counted_pool,
        cache_factory=open_cache,
    )
    first_a: asyncio.Task[ProjectResources] | None = None
    second_a: asyncio.Task[ProjectResources] | None = None
    b_task: asyncio.Task[ProjectResources] | None = None
    opened: list[ProjectResources] = []
    try:
        # 1. Two concurrent opens of A and one of B. Hold A inside migration
        # so the second A really waits on the project lock.
        first_a = asyncio.create_task(registry.open("A"))
        _ = await asyncio.wait_for(first_migration_entered.wait(), timeout=10)
        second_a = asyncio.create_task(registry.open("A"))
        b_task = asyncio.create_task(registry.open("B"))
        b = await asyncio.wait_for(b_task, timeout=10)
        opened.append(b)
        assert not second_a.done()
        _ = release_first_migration.set()

        # 3. Both A callers converge on one published object, one migration
        # run, and one writer. B opened independently.
        a_first, a_second = await asyncio.gather(first_a, second_a)
        opened.append(a_first)
        assert a_first is a_second
        assert a_first is registry.get("A")
        assert a_first.generation == 1
        assert migrations["A"] == 1
        assert len(writers["A"]) == 1
        assert len(pools["A"]) == 1
        assert migrations["B"] == 1
        assert len(writers["B"]) == 1
        assert b is not a_first

        # 2. Open, then close A. The old writer and pool are finished and the
        # cache is gone; B remains usable throughout.
        await _assert_writer_alive(b)
        await registry.close("A")
        assert not registry.is_open("A")
        assert a_first.writer.stopped_accepting()
        _assert_pool_closed(a_first)
        assert a_first.cache.get("after-close") is None
        await _assert_writer_alive(b)
        _assert_pool_reads(b)

        # Reopening A creates the next generation, not the retired object.
        reopened_a = await registry.open("A")
        opened.append(reopened_a)
        assert reopened_a is not a_first
        assert reopened_a.generation > a_first.generation
        assert migrations["A"] == 2
        assert len(writers["A"]) == 2
        await _assert_writer_alive(reopened_a)

        # 4. The second resource of C fails after the writer has started. The
        # partial set is rolled back, A and B stay intact, and a retry works.
        with pytest.raises(RuntimeError, match=_FAILED_SECOND_RESOURCE):
            _ = await registry.open("C")
        assert not registry.is_open("C")
        assert migrations["C"] == 1
        assert len(writers["C"]) == 1
        assert writers["C"][0].stopped_accepting()
        assert pools["C"] == []
        await _assert_writer_alive(reopened_a)
        _assert_pool_reads(b)

        retried_c = await registry.open("C")
        opened.append(retried_c)
        assert registry.is_open("C")
        assert migrations["C"] == 2
        assert len(writers["C"]) == 2
        assert len(pools["C"]) == 1
        assert not retried_c.writer.stopped_accepting()
        await _assert_writer_alive(retried_c)
        _assert_pool_reads(retried_c)
    finally:
        release_first_migration.set()
        for task in (first_a, second_a, b_task):
            if task is not None and not task.done():
                _ = task.cancel()
        for project_id in _PROJECT_IDS:
            await registry.close(project_id)
        for resources in opened:
            assert resources.writer.stopped_accepting()
        shutil.rmtree(runtime_dir, ignore_errors=True)


def _databases(tmp_path: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for project_id in _PROJECT_IDS:
        root = tmp_path / f"project-{project_id}"
        root.mkdir()
        found[project_id] = root / "state.db"
    return found


def _runtime_dir(tmp_path: Path) -> Path:
    shared_memory = Path("/", "dev", "shm")
    if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
        return Path(tempfile.mkdtemp(prefix="aconsole-d15-", dir=shared_memory))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    return runtime


def _assert_pool_closed(resources: ProjectResources) -> None:
    with pytest.raises(RuntimeError, match="read pool is closed"):
        with resources.read_pool.connection():
            raise AssertionError("closed pool lent a connection")


def _assert_pool_reads(resources: ProjectResources) -> None:
    with resources.read_pool.connection() as connection:
        assert _scalar(connection, "SELECT 1") == 1
        assert _scalar(connection, "SELECT count(*) FROM sqlite_master") > 0


async def _assert_writer_alive(resources: ProjectResources) -> None:
    def ping(connection: sqlite3.Connection) -> int:
        return _scalar(connection, "SELECT 1")

    assert await asyncio.wait_for(resources.writer.submit(ping), timeout=10) == 1
    assert not resources.writer.stopped_accepting()


async def _until(predicate: Callable[[], bool]) -> None:
    for _ in range(500):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not reached")


def _scalar(connection: sqlite3.Connection, sql: str) -> int:
    cursor = connection.execute(sql)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], int):
        raise AssertionError(f"expected one integer from {sql!r}")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
