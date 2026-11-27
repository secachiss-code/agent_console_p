"""Lend read-only connections from a fixed pool.

``connect`` is the D04 factory: it returns a connection with the project
PRAGMAs and that factory's thread policy. This pool does not open SQLite
itself. Each connection executes ``PRAGMA query_only = ON`` before the
first checkout. ``connection`` lends one connection to one consumer.
Leaving the context, including by an exception, returns it through
``finally``. D15 pairs the pool with the writer when a project opens.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeGuard

_Connect = Callable[[Path], sqlite3.Connection]


class SqliteReadPool:
    """Fixed set of query-only connections, one borrower each."""

    def __init__(self, path: Path, *, size: int, connect: _Connect) -> None:
        if size < 1:
            raise ValueError("read pool size must be positive")
        self._path: Path = path
        self._size: int = size
        self._connect: _Connect = connect
        self._idle: deque[sqlite3.Connection] = deque()
        self._condition: threading.Condition = threading.Condition()
        self._opened: int = 0
        self._closed: bool = False

    @contextmanager
    def connection(self) -> Generator[sqlite3.Connection]:
        """Lend one connection. The same object returns to the pool on exit."""
        borrowed = self._acquire()
        try:
            yield borrowed
        finally:
            self._release(borrowed)

    def close(self) -> None:
        """Reject new checkouts and close every connection that is idle."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            idle = tuple(self._idle)
            self._idle.clear()
            self._condition.notify_all()
        for connection in idle:
            self._discard(connection)

    def _acquire(self) -> sqlite3.Connection:
        with self._condition:
            while True:
                if self._closed:
                    raise RuntimeError("read pool is closed")
                if self._idle:
                    return self._idle.popleft()
                if self._opened < self._size:
                    self._opened += 1
                    break
                _ = self._condition.wait()
        try:
            connection = self._open()
        except BaseException:
            self._drop_slot()
            raise
        with self._condition:
            if not self._closed:
                return connection
        self._discard(connection)
        raise RuntimeError("read pool is closed")

    def _open(self) -> sqlite3.Connection:
        connection = self._connect(self._path)
        try:
            _enable_query_only(connection)
        except Exception:
            _close_quietly(connection)
            raise
        return connection

    def _release(self, connection: sqlite3.Connection) -> None:
        try:
            if connection.in_transaction:
                connection.rollback()
            _enable_query_only(connection)
        except (sqlite3.Error, RuntimeError):
            self._discard(connection)
            return
        with self._condition:
            if not self._closed:
                self._idle.append(connection)
                self._condition.notify()
                return
        self._discard(connection)

    def _discard(self, connection: sqlite3.Connection) -> None:
        try:
            _close_quietly(connection)
        finally:
            self._drop_slot()

    def _drop_slot(self) -> None:
        with self._condition:
            self._opened -= 1
            self._condition.notify()


def _enable_query_only(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA query_only = ON").close()
    if _pragma(connection) != 1:
        raise RuntimeError("read connection did not enable query_only")


def _pragma(connection: sqlite3.Connection) -> object:
    cursor = connection.execute("PRAGMA query_only")
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not _is_row(raw) or len(raw) != 1:
        return None
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _close_quietly(connection: sqlite3.Connection) -> None:
    try:
        connection.close()
    except sqlite3.Error:
        return
