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

A close that times out or is cancelled does not free the id. Until the writer
thread has really ended ``open`` is refused with ``SERVER_BUSY``, and another
``close`` waits for the same thread again.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.cache_db import CacheDb, open_cache
from infrastructure.persistence.keyed_loop_locks import KeyedLoopLocks
from infrastructure.persistence.migration_lock import migrate
from infrastructure.persistence.project_resources_dto import ProjectResources
from infrastructure.persistence.project_resources_release import (
    await_writer_ready,
    default_writer,
    read_pools,
    release,
    rollback,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.state_path_resolver import (
    STATE_DB_NAME,
    StatePathResolver,
    state_path_resolver,
)

type Migration = Callable[[Path], Awaitable[str | None]]
type WriterFactory = Callable[[Path], SqliteWriterThread]
type ReadPoolFactory = Callable[[Path], SqliteReadPool]
type CacheFactory = Callable[[Path], CacheDb]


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
            default_writer if writer_factory is None else writer_factory
        )
        self._read_pool_factory: ReadPoolFactory = (
            read_pools(read_pool_size) if read_pool_factory is None else read_pool_factory
        )
        self._cache_factory: CacheFactory = open_cache if cache_factory is None else cache_factory
        self._locks: KeyedLoopLocks = KeyedLoopLocks()
        self._resources: dict[str, ProjectResources] = {}
        self._generations: dict[str, int] = {}
        self._draining: dict[str, SqliteWriterThread] = {}

    async def open(self, project_id: str) -> ProjectResources:
        """Return the published contour, building it once when needed.

        The project lock covers both the lookup and the build. A concurrent
        caller waits and then sees the object the first caller published.
        """
        async with self._locks[project_id]:
            published = self._resources.get(project_id)
            if published is not None:
                return published
            if self.draining(project_id) is not None:
                raise _draining_error(project_id)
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
                writer = self.draining(project_id)
                if writer is not None:
                    await writer.aclose(timeout=self._close_timeout)
                return
            self._generations[project_id] = published.generation + 1
            self._draining[project_id] = published.writer
            await release(published, timeout=self._close_timeout)

    async def aclose(self, project_id: str) -> None:
        """Async alias matching the lifecycle vocabulary."""
        await self.close(project_id)

    def get(self, project_id: str) -> ProjectResources | None:
        """Return the published contour without opening anything."""
        return self._resources.get(project_id)

    def is_open(self, project_id: str) -> bool:
        """Report whether a contour is published for ``project_id``."""
        return project_id in self._resources

    def draining(self, project_id: str) -> SqliteWriterThread | None:
        """The writer of a withdrawn contour while its thread still runs."""
        writer = self._draining.get(project_id)
        if writer is not None and not writer.alive:
            del self._draining[project_id]
            return None
        return writer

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
            await await_writer_ready(writer)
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
            if writer is not None:
                self._draining[project_id] = writer
            await rollback(cache, read_pool, writer, timeout=self._close_timeout)
            raise

    def _canonical_state_path(self, project_id: str) -> Path:
        raw = self._resolve_state_path(project_id)
        path = raw if isinstance(raw, Path) else Path(raw)
        return path.expanduser().resolve(strict=False)


def _draining_error(project_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.SERVER_BUSY,
        category=ErrorCategory.INFRA,
        message="The database of this project is still closing",
        retryable=True,
        details={"check": "project_database", "project_id": project_id},
    )


ProjectRegistry = ProjectDbRegistry

__all__ = [
    "ProjectDbRegistry",
    "ProjectRegistry",
    "ProjectResources",
    "STATE_DB_NAME",
    "StatePathResolver",
    "state_path_resolver",
]
