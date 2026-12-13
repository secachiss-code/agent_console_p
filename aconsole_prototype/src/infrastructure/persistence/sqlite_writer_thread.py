"""Serialize project writes on a private thread and drain accepted work at shutdown."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from queue import Full, Queue, ShutDown
from typing import Literal

from infrastructure.persistence.sqlite_writer_job import WriterJob, run_transaction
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
        self._queue: Queue[WriterJob] = Queue(maxsize=128)
        self._gate: threading.Lock = threading.Lock()
        self._journal_lock: threading.Lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed: bool = False
        self._stopped_accepting: threading.Event = threading.Event()
        self._running: str = ""
        self._finished: Future[None] = Future()
        # A running future cannot be cancelled through the wrappers that wait for it.
        _ = self._finished.set_running_or_notify_cancel()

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

        name = getattr(operation, "__qualname__", type(operation).__name__)
        job = WriterJob(name=str(name), run=run, succeed=succeed, fail=fail)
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

    @property
    def alive(self) -> bool:
        """Whether the thread may still hold the database."""
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def depth(self) -> int:
        """Accepted operations that are not finished yet, the running one included."""
        return self._queue.unfinished_tasks

    @property
    def running(self) -> str:
        """The name of the operation being executed, without its arguments."""
        return self._running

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
        """Wait for the thread without holding a worker of the shared executor."""
        with self._gate:
            self._stop_accepting()
            thread = self._thread
        if thread is None:
            return
        done, _ = await asyncio.wait({asyncio.wrap_future(self._finished)}, timeout=timeout)
        if not done:
            raise TimeoutError("writer is still draining")
        thread.join()  # Only the last instructions of the thread are left.

    def _stop_accepting(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.shutdown(immediate=False)
            self._stopped_accepting.set()

    def _enqueue(self, job: WriterJob) -> None:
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
        if self._journal is not None:
            with self._journal_lock:
                self._journal.append(event)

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
            self._finished.set_result(None)

    def _consume(self, connection: sqlite3.Connection) -> None:
        while True:
            try:
                job = self._queue.get()
            except ShutDown:
                return
            self._running = job.name
            try:
                run_transaction(connection, job, lambda: self._note("commit"))
            finally:
                self._running = ""
                self._queue.task_done()
