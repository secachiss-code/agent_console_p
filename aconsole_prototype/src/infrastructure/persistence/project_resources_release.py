"""Build, check and release the resources of one project contour."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from infrastructure.persistence.cache_db import CacheDb
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.project_resources_dto import ProjectResources
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def default_writer(path: Path) -> SqliteWriterThread:
    return SqliteWriterThread(path, connect=open_project_writer)


def read_pools(size: int) -> Callable[[Path], SqliteReadPool]:
    def make(path: Path) -> SqliteReadPool:
        return SqliteReadPool(path, size=size, connect=open_project_reader)

    return make


async def await_writer_ready(writer: SqliteWriterThread) -> None:
    """Prove the worker opened its private connection before publishing."""

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    await writer.submit(ping)


async def rollback(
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


async def close_cache(resources: ProjectResources) -> None:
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


async def release(resources: ProjectResources, *, timeout: float) -> None:
    """Close the cache and the readers, then wait until the writer has drained."""
    errors: list[BaseException] = []
    try:
        await close_cache(resources)
    except BaseException as error:
        errors.append(error)
    try:
        resources.read_pool.close()
    except BaseException as error:
        errors.append(error)
    try:
        await resources.writer.aclose(timeout=timeout)
    except BaseException as error:
        errors.append(error)
    if errors:
        raise errors[0]
