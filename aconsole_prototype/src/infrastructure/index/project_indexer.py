"""Keep one project's file inventory and code index equal to its working tree.

``watch`` compares metadata every two seconds. Files that changed are read
after half a second of rest; every few minutes, and whenever a person asks, a
full pass compares the contents as well. Parsing is CPU-bound Python (``ast``)
and tree-sitter walks; on CPython 3.15t without the GIL the pool runs it on
all cores of this process, while grammars that still need the GIL stay behind
``tree_sitter_gate.parse_lock`` (see ``docs/09_FREE_THREADING.md``).

Symbols are committed in short portions, so that other writes of the project
never wait for the whole pass; the records follow under the next revision, and an
interrupted first pass goes on from what it has saved. A file that stopped parsing
keeps its previous symbols in ``code_files``; its inventory record already carries
the new digest, so readers see them as outdated. Only one pass runs at a time.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path
from typing import final

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from infrastructure.index.file_parsing import ReadFile, read_changed
from infrastructure.index.project_indexer_dto import IndexState, IndexStatus
from infrastructure.index.saved_inventory import paths_in, save_portion, saved_records
from infrastructure.index.tree_walk import TreeEntry, walk_tree
from infrastructure.persistence.code_index_reads import index_counts
from infrastructure.persistence.code_index_store import remove_file
from infrastructure.persistence.file_inventory_store import counters, save_inventory
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

POLL_S = 2.0
_QUIET_S = 0.5
_QUIET_TRIES = 10
_FULL_S = 300.0
_PORTION_S = 0.1  # how long one commit of the index may hold the writer
_SHARE = 20  # watching may take at most 1/20 of the time
_UNREAD = (FileState.UNREADABLE, FileState.TOO_LARGE)

type Published = Callable[[Mapping[str, FileRecord], int], None]


@final
class ProjectIndexer:
    """Owns the background index pass of one open project."""
    def __init__(
        self, project_id: str, root: Path, writer: SqliteWriterThread,
        *, workers: int | None = None, published: Published | None = None,
        budget: AbstractContextManager[object] | None = None,
    ) -> None:
        self._project = project_id
        self._root = root
        self._writer = writer
        self._workers = workers or os.process_cpu_count() or 1
        self._published = published
        self._budget = budget
        self._walking = asyncio.Event()
        self._walking.set()
        self._status: IndexStatus = IndexStatus(IndexState.IDLE)
        self._files: dict[str, FileRecord] | None = None
        self._seen: dict[str, TreeEntry] = {}
        self._walk_s = 0.0
        self._full_at = 0.0
        self._task: asyncio.Task[IndexStatus] | None = None
        self._watch: asyncio.Task[None] | None = None

    @property
    def status(self) -> IndexStatus:
        return self._status

    @property
    def watching(self) -> bool:
        return self._watch is not None and not self._watch.done()

    def refresh(self, *, full: bool = True) -> asyncio.Task[IndexStatus]:
        """Start a pass, or return the one that is already running."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(full), name=f"index-{self._project}")
        return self._task

    def watch(self) -> None:
        """Index now and keep the index fresh until ``close``."""
        if not self.watching:
            self._watch = asyncio.create_task(self._repeat(), name=f"index-watch-{self._project}")

    async def _repeat(self) -> None:
        while True:
            _ = await self._walking.wait()
            full = self._files is None or time.monotonic() - self._full_at > _FULL_S
            _ = await asyncio.shield(self.refresh(full=full))
            await asyncio.sleep(max(POLL_S, self._walk_s * _SHARE))

    def pause(self, paused: bool) -> None:
        """Hold back the planned walks; a pass that has started is finished."""
        if paused:
            self._walking.clear()
        else:
            self._walking.set()

    async def close(self) -> None:
        for task in (self._watch, self._task):
            if task is not None and not task.done():
                _ = task.cancel()
                _ = await asyncio.gather(task, return_exceptions=True)

    async def _run(self, full: bool) -> IndexStatus:
        started = time.monotonic()
        before: IndexStatus = self._status
        try:
            if full:
                self._status = replace(before, state=IndexState.INDEXING, error=None)
            known, first = self._files, self._files is None
            if known is None:
                known = await self._writer.submit(saved_records)
            entries = await asyncio.to_thread(walk_tree, self._root)
            self._walk_s = time.monotonic() - started
            paths = self._suspects(entries)
            if paths and not first:
                self._status = replace(before, state=IndexState.INDEXING, error=None)
                entries = await self._settled(entries, paths)
                paths = self._suspects(entries)
            changed = await asyncio.to_thread(
                read_changed, self._root, entries, known,
                sorted(entries) if full else paths, self._workers, self._budget)
            removed = sorted(known.keys() - entries.keys())
            await self._publish(known, changed, removed, first)
        except asyncio.CancelledError:
            self._status = replace(before, state=IndexState.IDLE)
            raise
        except Exception as error:  # noqa: BLE001 - reported to the panel, not raised
            self._status = replace(before, state=IndexState.FAILED, error=str(error))
            return self._status
        self._seen = entries
        self._full_at = time.monotonic() if full else self._full_at
        self._status = replace(
            self._status, state=IndexState.READY, error=None,
            checked_at_epoch_ms=time.time_ns() // 1_000_000)
        if full or changed or removed:
            parsed = sum(item.index is not None for item in changed)
            self._status = replace(self._status, parsed=parsed, removed=len(removed),
                                   duration_ms=int((time.monotonic() - started) * 1000))
        return self._status

    def _suspects(self, entries: Mapping[str, TreeEntry]) -> list[str]:
        return sorted(path for path, entry in entries.items() if self._seen.get(path) != entry)

    async def _settled(
        self, entries: dict[str, TreeEntry], paths: Sequence[str],
    ) -> dict[str, TreeEntry]:
        """Wait until the changed files rest; a file that never does is read anyway."""
        for _ in range(_QUIET_TRIES):
            await asyncio.sleep(_QUIET_S)
            fresh = await asyncio.to_thread(walk_tree, self._root)
            rested = all(fresh.get(path) == entries.get(path) for path in paths)
            entries, paths = fresh, self._suspects(fresh)
            if rested:
                break
        return entries

    async def _publish(
        self, known: dict[str, FileRecord], changed: Sequence[ReadFile], removed: Sequence[str],
        first: bool,
    ) -> None:
        if not (first or changed or removed):
            return

        parsed = [item.index for item in changed if item.index is not None]
        while parsed:
            done = await self._writer.submit(
                lambda connection: save_portion(connection, self._project, parsed, _PORTION_S))
            del parsed[:done]

        def commit(connection: sqlite3.Connection) -> tuple[int, tuple[int, int, int | None]]:
            for path in removed:
                remove_file(connection, self._project, path)
            records = known.values() if first else ()
            revision = save_inventory(
                connection, (*records, *(item.record for item in changed)), removed) \
                if changed or removed or counters(connection)[0] == 0 else counters(connection)[0]
            return revision, index_counts(connection)

        revision, (files, symbols, stamp) = await self._writer.submit(commit)
        gone = frozenset(removed)
        records = {path: record for path, record in known.items() if path not in gone}
        records.update((item.record.path, item.record) for item in changed)
        self._files = records
        self._status = replace(
            self._status, files=files, symbols=symbols, updated_at_epoch_ms=stamp,
            revision=revision,
            skipped=paths_in(records, FileState.SYNTAX_ERROR), unread=paths_in(records, *_UNREAD))
        if self._published is not None:
            self._published(records, revision)
