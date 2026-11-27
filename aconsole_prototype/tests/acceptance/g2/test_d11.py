from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard

import pytest

from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def test_rolled_back_insert_stays_invisible_to_the_next_request(tmp_path: Path) -> None:
    asyncio.run(_rolled_back_insert(tmp_path))


async def _rolled_back_insert(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    _create_probe(database)
    loop_thread = threading.get_ident()
    opened_on: list[int] = []
    opened_paths: list[Path] = []
    opened: list[sqlite3.Connection] = []
    used_on: list[int] = []
    used: list[sqlite3.Connection] = []
    trace: list[str] = []
    delivered: list[int] = []
    failure = RuntimeError("write failed")

    def connect(path: Path) -> sqlite3.Connection:
        opened_on.append(threading.get_ident())
        opened_paths.append(path)
        connection = sqlite3.connect(path)
        _ = connection.execute("PRAGMA foreign_keys = ON")
        _ = connection.execute("PRAGMA journal_mode = WAL")
        opened.append(connection)
        return connection

    def insert_and_fail(connection: sqlite3.Connection) -> None:
        trace.append("insert")
        used_on.append(threading.get_ident())
        used.append(connection)
        _ = connection.execute("INSERT INTO probe (value) VALUES (?)", ("first",))
        raise failure

    def read_probe(connection: sqlite3.Connection) -> tuple[str, ...]:
        trace.append("read")
        used_on.append(threading.get_ident())
        used.append(connection)
        return _values(connection)

    writer = SqliteWriterThread(database, connect=connect)
    writer.start()
    try:
        first = writer.submit(insert_and_fail)
        second = writer.submit(read_probe)
        first.add_done_callback(_remember(delivered))
        second.add_done_callback(_remember(delivered))
        with pytest.raises(RuntimeError, match="write failed") as caught:
            await first
        assert caught.value is failure
        assert await second == ()
        assert _stored_values(database) == ()
    finally:
        writer.close()

    assert trace == ["insert", "read"]
    assert opened_paths == [database]
    assert opened_on != []
    worker = opened_on[0]
    assert opened_on == [worker]
    assert worker != loop_thread
    assert used_on == [worker, worker]
    assert used == [opened[0], opened[0]]
    # set_result schedules done callbacks; yield once so both have run.
    await asyncio.sleep(0)
    assert delivered == [loop_thread, loop_thread]


def _create_probe(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        _ = connection.execute("CREATE TABLE probe (value TEXT NOT NULL) STRICT")
        connection.commit()
    finally:
        connection.close()


def _stored_values(path: Path) -> tuple[str, ...]:
    connection = sqlite3.connect(path)
    try:
        return _values(connection)
    finally:
        connection.close()


def _values(connection: sqlite3.Connection) -> tuple[str, ...]:
    cursor = connection.execute("SELECT value FROM probe")
    values: list[str] = []
    try:
        while True:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if raw is None:
                break
            values.append(_cell(raw))
    finally:
        cursor.close()
    return tuple(values)


def _cell(raw: object) -> str:
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], str):
        raise AssertionError("probe row is not a text value")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _remember(sink: list[int]) -> Callable[[object], None]:
    def record(_future: object) -> None:
        sink.append(threading.get_ident())

    return record
