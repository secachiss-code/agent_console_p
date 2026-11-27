"""Serialize project writes on a private thread and drain accepted work at shutdown."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from queue import Full, Queue, ShutDown
from typing import Literal

from infrastructure.persistence.sqlite_writer_outcome import (
    Done,
    Failed,
    schedule_outcome,
)
from infrastructure.persistence.sqlite_writer_outcome import (
    deliver_if_pending as deliver_if_pending,
)

type WriterEvent = Literal["accepted", "commit", "worker closed"]
_Connect = Callable[[Path], sqlite3.Connection]


@dataclass(frozen=True, slots=True)
class _Job:
    run: Callable[[sqlite3.Connection], None]
    succeed: Callable[[], None]
    fail: Callable[[BaseException], None]


class SqliteWriterThread:
    def __init__(
        self,
        path: Path,
        *,
        connect: _Connect,
        journal: list[WriterEvent] | None = None,
    ) -> None:
        self._path: Path = path
        self._connect: _Connect = connect
        self._journal: list[WriterEvent] | None = journal
        queue: Queue[_Job] = Queue(maxsize=128)
        self._queue: Queue[_Job] = queue
        self._gate: threading.Lock = threading.Lock()
        self._journal_lock: threading.Lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed: bool = False
        self._stopped_accepting: threading.Event = threading.Event()

    def start(self) -> None:
        with self._gate:
            if self._closed:
                raise RuntimeError("writer is closed")
            if self._thread is not None:
                raise RuntimeError("writer is already started")
            worker = threading.Thread(
                target=self._serve,
                name=f"sqlite-writer-{self._path.name}",
            )
            self._thread = worker
            try:
                worker.start()
            except BaseException:
                self._thread = None
                raise

    def submit[T](self, operation: Callable[[sqlite3.Connection], T]) -> asyncio.Future[T]:
        """Queue ``operation``. The future completes on the loop after commit."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[T] = loop.create_future()
        held: list[T] = []

        def run(connection: sqlite3.Connection) -> None:
            held.append(operation(connection))

        def succeed() -> None:
            schedule_outcome(loop, future, Done(held[0]))

        def fail(error: BaseException) -> None:
            schedule_outcome(loop, future, Failed(error))

        job = _Job(run=run, succeed=succeed, fail=fail)
        with self._gate:
            if self._closed or self._thread is None:
                _ = future.cancel()
                if self._closed:
                    raise RuntimeError("writer is closed")
                raise RuntimeError("writer is not running")
            try:
                self._enqueue(job)
            except Full:
                _ = future.cancel()
                raise RuntimeError("writer queue is full") from None
            except ShutDown:
                _ = future.cancel()
                raise RuntimeError("writer is closed") from None
        return future

    def stopped_accepting(self) -> bool:
        return self._stopped_accepting.is_set()

    def close(self, *, timeout: float | None = None) -> None:
        with self._gate:
            thread = self._thread
            if thread is threading.current_thread():
                raise RuntimeError("writer cannot join itself")
            self._stop_accepting()
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                raise TimeoutError("writer is still draining")

    async def aclose(self, *, timeout: float = 5.0) -> None:
        await asyncio.to_thread(self.close, timeout=timeout)

    def _stop_accepting(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.shutdown(immediate=False)
            self._stopped_accepting.set()

    def _enqueue(self, job: _Job) -> None:
        journal = self._journal
        with self._journal_lock:
            if journal is not None:
                journal.append("accepted")
            try:
                self._queue.put_nowait(job)
            except (Full, ShutDown):
                if journal is not None:
                    _ = journal.pop()
                raise

    def _note(self, event: WriterEvent) -> None:
        journal = self._journal
        if journal is None:
            return
        with self._journal_lock:
            journal.append(event)

    def _serve(self) -> None:
        try:
            connection = self._connect(self._path)
            try:
                connection.isolation_level = None
                self._consume(connection)
            finally:
                connection.close()
        except BaseException as error:
            with self._gate:
                self._stop_accepting()
            while True:
                try:
                    job = self._queue.get_nowait()
                except ShutDown:
                    break
                try:
                    job.fail(error)
                finally:
                    self._queue.task_done()
        finally:
            self._note("worker closed")

    def _consume(self, connection: sqlite3.Connection) -> None:
        while True:
            try:
                job = self._queue.get()
            except ShutDown:
                return
            try:
                self._transaction(connection, job)
            finally:
                self._queue.task_done()

    def _transaction(self, connection: sqlite3.Connection, job: _Job) -> None:
        try:
            connection.execute("BEGIN IMMEDIATE").close()
            job.run(connection)
            connection.execute("COMMIT").close()
        except BaseException as error:
            try:
                if connection.in_transaction:
                    connection.execute("ROLLBACK").close()
            except sqlite3.Error as rollback_error:
                job.fail(error)
                raise RuntimeError("writer rollback failed") from rollback_error
            job.fail(error)
            if not isinstance(error, Exception):
                raise
            return
        self._note("commit")
        job.succeed()
