"""Close drains accepted writes. Cancelling the wait does not drop them."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard, override

import pytest

from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, WriterEvent


@pytest.mark.thread_unsafe
def test_close_commits_accepted_writes_when_the_wait_is_cancelled(tmp_path: Path) -> None:
    asyncio.run(_close_commits_accepted_writes(tmp_path))


async def _close_commits_accepted_writes(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    _create_probe(database)
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    previous = loop.get_exception_handler()
    errors: list[BaseException] = []
    loop.set_exception_handler(_capture(errors))
    journal: list[WriterEvent] = []
    opened_on: list[int] = []
    used_on: list[int] = []
    closed_on: list[int] = []
    delivered: list[int] = []
    runs: list[str] = []
    entered = threading.Event()
    barrier = threading.Barrier(2)
    writer = SqliteWriterThread(database, connect=_connect(opened_on, closed_on), journal=journal)
    closer: threading.Thread | None = None
    try:
        writer.start()
        first = writer.submit(_first(runs, used_on, entered, barrier))
        assert await asyncio.to_thread(entered.wait, 5)
        second = writer.submit(_second(runs, used_on))
        second.add_done_callback(_remember(delivered))
        first_wait = asyncio.create_task(_wait(first))
        await asyncio.sleep(0)
        _ = first_wait.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first_wait
        assert first.cancelled()
        assert runs == ["first"]
        assert journal == ["accepted", "accepted"]
        assert _stored_values(database) == ()

        closer = threading.Thread(target=writer.close, name="writer-close")
        closer.start()
        await _until_stopped(writer)
        _reject_new(writer)
        assert runs == ["first"]
        assert _stored_values(database) == ()

        _ = await asyncio.to_thread(barrier.wait, 5)
        assert await asyncio.wait_for(second, timeout=5) == "second"
        await asyncio.to_thread(closer.join, 5)
        await asyncio.sleep(0)

        assert not closer.is_alive()
        assert runs == ["first", "second"]
        assert _stored_values(database) == ("first", "second")
        assert journal == [
            "accepted",
            "accepted",
            "commit",
            "commit",
            "worker closed",
        ]
        assert first.cancelled()
        assert second.done() and not second.cancelled()
        assert errors == []
        assert delivered == [loop_thread]
        worker = _only(opened_on)
        assert worker != loop_thread
        assert used_on == [worker, worker]
        assert closed_on == [worker]
        assert _workers() == []
        assert writer.stopped_accepting()
        _reject_new(writer)
    finally:
        _unblock(barrier)
        await asyncio.to_thread(writer.close)
        if closer is not None:
            await asyncio.to_thread(closer.join, 5)
        await asyncio.sleep(0)
        loop.set_exception_handler(previous)


def _first(
    runs: list[str],
    used_on: list[int],
    entered: threading.Event,
    barrier: threading.Barrier,
) -> Callable[[sqlite3.Connection], str]:
    def operation(connection: sqlite3.Connection) -> str:
        runs.append("first")
        used_on.append(threading.get_ident())
        entered.set()
        _ = barrier.wait(timeout=5)
        _ = connection.execute("INSERT INTO probe (value) VALUES (?)", ("first",))
        return "first"

    return operation


def _second(runs: list[str], used_on: list[int]) -> Callable[[sqlite3.Connection], str]:
    def operation(connection: sqlite3.Connection) -> str:
        runs.append("second")
        used_on.append(threading.get_ident())
        _ = connection.execute("INSERT INTO probe (value) VALUES (?)", ("second",))
        return "second"

    return operation


def _connect(
    opened_on: list[int],
    closed_on: list[int],
) -> Callable[[Path], sqlite3.Connection]:
    class Tracked(sqlite3.Connection):
        @override
        def close(self) -> None:
            closed_on.append(threading.get_ident())
            super().close()

    def connect(path: Path) -> sqlite3.Connection:
        opened_on.append(threading.get_ident())
        connection = sqlite3.connect(path, factory=Tracked)
        _ = connection.execute("PRAGMA foreign_keys = ON")
        _ = connection.execute("PRAGMA journal_mode = WAL")
        return connection

    return connect


def _reject_new(writer: SqliteWriterThread) -> None:
    with pytest.raises(RuntimeError, match="writer is closed"):
        _ = writer.submit(_refused)


def _refused(_connection: sqlite3.Connection) -> None:
    raise AssertionError("writer accepted a request after close began")


async def _wait(future: asyncio.Future[str]) -> str:
    return await future


async def _until_stopped(writer: SqliteWriterThread) -> None:
    for _ in range(500):
        if writer.stopped_accepting():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("close did not stop acceptance")


def _unblock(barrier: threading.Barrier) -> None:
    if not barrier.broken:
        barrier.abort()


def _workers() -> list[threading.Thread]:
    return [item for item in threading.enumerate() if item.name.startswith("sqlite-writer-")]


def _only(idents: list[int]) -> int:
    if len(idents) != 1:
        raise AssertionError(f"expected one worker thread, saw {idents}")
    return idents[0]


def _capture(
    sink: list[BaseException],
) -> Callable[[asyncio.AbstractEventLoop, dict[str, object]], None]:
    def handler(_loop: asyncio.AbstractEventLoop, context: dict[str, object]) -> None:
        found = context.get("exception")
        if isinstance(found, BaseException):
            sink.append(found)
            return
        message = context.get("message")
        if isinstance(message, str) and message:
            sink.append(RuntimeError(message))

    return handler


def _remember(sink: list[int]) -> Callable[[object], None]:
    def record(_future: object) -> None:
        sink.append(threading.get_ident())

    return record


def _create_probe(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        _ = connection.execute("CREATE TABLE probe (value TEXT NOT NULL) STRICT")
        connection.commit()
    finally:
        connection.close()


def _stored_values(path: Path) -> tuple[str, ...]:
    connection = sqlite3.connect(path, timeout=1)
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
