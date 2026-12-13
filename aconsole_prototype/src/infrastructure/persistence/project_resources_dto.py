"""The persistence resources of one open project."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from infrastructure.persistence.cache_db import CacheDb
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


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
