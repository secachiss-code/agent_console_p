"""Publish one fully built E1 contour per project id.

The registry resolves a project id to its canonical ``state.db`` path, runs
the D24 migration, starts the single project writer, creates the read pool,
and opens the bounded cache. Nothing is published until every resource is
ready. ``open`` for an already published project returns the same object.

All work for one project id happens under that id's ``asyncio.Lock``. Two
concurrent first opens therefore converge on one writer and one migration
run. ``close`` takes the same lock, removes the published object, releases
the cache, returns read connections, and drains the writer. The next
``open`` builds a new generation. A failed build releases only its own
partial resources and leaves neighbouring projects untouched.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import weakref
from collections.abc import Awaitable, Callable, Set
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from infrastructure.persistence.cache_db import CacheDb, open_cache
from infrastructure.persistence.migration_lock import migrate
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

STATE_DB_NAME = "state.db"

type StatePathResolver = Callable[[str], Path | str]
type Migration = Callable[[Path], Awaitable[str | None]]
type WriterFactory = Callable[[Path], SqliteWriterThread]
type ReadPoolFactory = Callable[[Path], SqliteReadPool]
type CacheFactory = Callable[[Path], CacheDb]


@dataclass(frozen=True, slots=True)
class ProjectResources:
    """The published E1 resources for one open project."""

    project_id: str
    state_path: Path
    writer: SqliteWriterThread
    read_pool: SqliteReadPool
    cache: CacheDb
    generation: int
    cache_owner_loop: asyncio.AbstractEventLoop
    cache_owner_thread: int

    @property
    def state_db_path(self) -> Path:
        """Alias for the canonical database path from D23."""
        return self.state_path

    @property
    def writer_thread(self) -> SqliteWriterThread:
        """Alias used by lifecycle callers that name the writer explicitly."""
        return self.writer

    @property
    def reads(self) -> SqliteReadPool:
        """Alias for the read pool."""
        return self.read_pool

    @property
    def cache_db(self) -> CacheDb:
        """Alias for the bounded cache."""
        return self.cache


class _AccessView(Protocol):
    @property
    def project_ids(self) -> Set[str]: ...


class _FoundProject(Protocol):
    @property
    def root_path(self) -> str: ...


class _ProjectFinder(Protocol):
    def find(self, access: _AccessView, project_id: str) -> _FoundProject: ...


def state_path_resolver(
    finder: _ProjectFinder,
    access: _AccessView,
) -> StatePathResolver:
    """Build a D23-backed resolver for the registry constructor.

    D23 returns the stored root after checking that ``access`` contains the
    project id. The canonical state database lives at ``root/state.db``.
    """

    def resolve(project_id: str) -> Path:
        found = finder.find(access, project_id)
        return Path(found.root_path) / STATE_DB_NAME

    return resolve


class _ProjectLocks:
    """One asyncio lock per project id, per running event loop."""

    def __init__(self) -> None:
        self._guard: threading.Lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def __getitem__(self, project_id: str) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        with self._guard:
            locks = self._by_loop.get(loop)
            if locks is None:
                locks = {}
                self._by_loop[loop] = locks
            lock = locks.get(project_id)
            if lock is None:
                lock = asyncio.Lock()
                locks[project_id] = lock
            return lock


class ProjectDbRegistry:
    """Single-flight owner of the E1 persistence contour per project id."""

    def __init__(
        self,
        resolve_state_path: StatePathResolver,
        runtime_dir: Path,
        *,
        read_pool_size: int = 4,
        close_timeout: float = 5.0,
        migration: Migration | None = None,
        writer_factory: WriterFactory | None = None,
        read_pool_factory: ReadPoolFactory | None = None,
        cache_factory: CacheFactory | None = None,
    ) -> None:
        if read_pool_size < 1:
            raise ValueError("read pool size must be positive")
        if close_timeout < 0:
            raise ValueError("close timeout must not be negative")
        self._resolve_state_path: StatePathResolver = resolve_state_path
        self._runtime_dir: Path = runtime_dir
        self._close_timeout: float = close_timeout
        self._migration: Migration = migrate if migration is None else migration
        self._writer_factory: WriterFactory = (
            _default_writer if writer_factory is None else writer_factory
        )
        self._read_pool_factory: ReadPoolFactory = (
            _read_pool_factory(read_pool_size) if read_pool_factory is None else read_pool_factory
        )
        self._cache_factory: CacheFactory = open_cache if cache_factory is None else cache_factory
        self._locks: _ProjectLocks = _ProjectLocks()
        self._resources: dict[str, ProjectResources] = {}
        self._generations: dict[str, int] = {}

    async def open(self, project_id: str) -> ProjectResources:
        """Return the published contour, building it once when needed.

        The project lock covers both the lookup and the build. A concurrent
        caller waits and then sees the object the first caller published.
        """

        async with self._locks[project_id]:
            published = self._resources.get(project_id)
            if published is not None:
                return published
            return await self._open_once(project_id)

    async def close(self, project_id: str) -> None:
        """Withdraw the contour, then release its resources in reverse order.

        Holding the project lock until the writer has drained means an
        ``open`` racing with ``close`` observes the next generation only
        after the previous generation is fully gone. Closing an id that is
        not open is a no-op.
        """

        async with self._locks[project_id]:
            published = self._resources.pop(project_id, None)
            if published is None:
                return
            self._generations[project_id] = published.generation + 1
            await self._release(published)

    async def aclose(self, project_id: str) -> None:
        """Async alias matching the lifecycle vocabulary."""
        await self.close(project_id)

    def get(self, project_id: str) -> ProjectResources | None:
        """Return the published contour without opening anything."""
        return self._resources.get(project_id)

    def is_open(self, project_id: str) -> bool:
        """Report whether a contour is published for ``project_id``."""
        return project_id in self._resources

    async def _open_once(self, project_id: str) -> ProjectResources:
        state_path = self._canonical_state_path(project_id)
        generation = self._generations.get(project_id, 0) + 1
        writer: SqliteWriterThread | None = None
        read_pool: SqliteReadPool | None = None
        cache: CacheDb | None = None
        try:
            _ = await self._migration(state_path)
            writer = self._writer_factory(state_path)
            writer.start()
            await _await_writer_ready(writer)
            read_pool = self._read_pool_factory(state_path)
            cache = self._cache_factory(self._runtime_dir)
            loop = asyncio.get_running_loop()
            resources = ProjectResources(
                project_id=project_id,
                state_path=state_path,
                writer=writer,
                read_pool=read_pool,
                cache=cache,
                generation=generation,
                cache_owner_loop=loop,
                cache_owner_thread=threading.get_ident(),
            )
            self._resources[project_id] = resources
            self._generations[project_id] = generation
            return resources
        except BaseException:
            await _rollback(cache, read_pool, writer, timeout=self._close_timeout)
            raise

    def _canonical_state_path(self, project_id: str) -> Path:
        raw = self._resolve_state_path(project_id)
        path = raw if isinstance(raw, Path) else Path(raw)
        return path.expanduser().resolve(strict=False)

    async def _release(self, resources: ProjectResources) -> None:
        errors: list[BaseException] = []
        try:
            await _close_cache(resources)
        except BaseException as error:
            errors.append(error)
        try:
            resources.read_pool.close()
        except BaseException as error:
            errors.append(error)
        try:
            await resources.writer.aclose(timeout=self._close_timeout)
        except BaseException as error:
            errors.append(error)
        if errors:
            raise errors[0]


def _default_writer(path: Path) -> SqliteWriterThread:
    return SqliteWriterThread(path, connect=open_project_writer)


def _read_pool_factory(size: int) -> ReadPoolFactory:
    def make(path: Path) -> SqliteReadPool:
        return SqliteReadPool(path, size=size, connect=open_project_reader)

    return make


async def _await_writer_ready(writer: SqliteWriterThread) -> None:
    """Prove the worker opened its private connection before publishing."""

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    await writer.submit(ping)


async def _rollback(
    cache: CacheDb | None,
    read_pool: SqliteReadPool | None,
    writer: SqliteWriterThread | None,
    *,
    timeout: float,
) -> None:
    """Release a partially built contour without masking the build error."""

    if cache is not None:
        _close_quietly(cache)
    if read_pool is not None:
        try:
            read_pool.close()
        except BaseException:
            pass
    if writer is not None:
        try:
            await writer.aclose(timeout=timeout)
        except BaseException:
            pass


async def _close_cache(resources: ProjectResources) -> None:
    cache = resources.cache
    if threading.get_ident() == resources.cache_owner_thread:
        cache.close()
        return
    owner = resources.cache_owner_loop
    if owner.is_running() and not owner.is_closed():
        future = asyncio.run_coroutine_threadsafe(_close_cache_on_owner(cache), owner)
        await asyncio.wrap_future(future)
        return
    cache.close()


async def _close_cache_on_owner(cache: CacheDb) -> None:
    cache.close()


def _close_quietly(cache: CacheDb) -> None:
    try:
        cache.close()
    except BaseException:
        return


ProjectRegistry = ProjectDbRegistry

__all__ = [
    "ProjectDbRegistry",
    "ProjectRegistry",
    "ProjectResources",
    "STATE_DB_NAME",
    "StatePathResolver",
    "state_path_resolver",
]
