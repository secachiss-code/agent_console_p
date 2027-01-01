"""Keep one project's file inventory and code index equal to its working tree.

``watch`` compares metadata every two seconds. Files that changed are read
after half a second of rest; every few minutes, and whenever a person asks, a
full pass compares the contents as well.

Files are read by the pool of the daemon and written as they get ready, in short
portions (see ``index_publication``): other writes of the project never wait for
the whole pass, and the sources in memory stay limited. After a failure the saved
state is read anew, because a part of the pass may already be in the database. A
file that stopped parsing keeps its previous symbols; its record already carries
the new digest, so readers see them as outdated. Only one pass runs at a time.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import replace
from pathlib import Path
from typing import final

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from domain.analysis.code_facts_dto import RoleHints
from infrastructure.index.file_parsing import read_changed
from infrastructure.index.index_publication import IndexPublication
from infrastructure.index.parse_pool import ParsePool
from infrastructure.index.project_indexer_dto import IndexState, IndexStatus
from infrastructure.index.project_root import ProjectRoot
from infrastructure.index.saved_inventory import paths_in, saved_inventory
from infrastructure.index.test_config import load_hints
from infrastructure.index.tree_walk import NO_SKIP, TreeEntry, walk_tree
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

POLL_S = 2.0
_QUIET_S = 0.5
_QUIET_TRIES = 10
_FULL_S = 300.0
_SHARE = 20  # watching may take at most 1/20 of the time
_UNREAD = (FileState.UNREADABLE, FileState.TOO_LARGE)

type Published = Callable[[Mapping[str, FileRecord], int], None]


@final
class ProjectIndexer:
    """Owns the background index pass of one open project."""
    def __init__(
        self, project_id: str, root: Path, writer: SqliteWriterThread,
        *, pool: ParsePool, published: Published | None = None, skip: frozenset[str] = NO_SKIP,
    ) -> None:
        self._project = project_id
        self._root = root
        self._skip = skip
        self._writer = writer
        self._pool = pool
        self._published = published
        self._walking = asyncio.Event()
        self._walking.set()
        self._status: IndexStatus = IndexStatus(IndexState.IDLE)
        self._files: dict[str, FileRecord] | None = None
        self._seen: dict[str, TreeEntry] = {}
        self._walk_s = 0.0
        self._full_at = 0.0
        self._task: asyncio.Task[IndexStatus] | None = None
        self._watch: asyncio.Task[None] | None = None
        self._hints: RoleHints | None = None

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
        work: IndexPublication | None = None
        try:
            if full:
                self._status = replace(before, state=IndexState.INDEXING, error=None)
            known, unfinished = self._files, False
            if first := known is None:
                saved = await self._writer.submit(saved_inventory)
                known, unfinished = saved.files, saved.unfinished
            entries = await asyncio.to_thread(walk_tree, self._root, self._skip)
            self._walk_s = time.monotonic() - started
            paths = self._suspects(entries)
            if paths and not first:
                self._status = replace(before, state=IndexState.INDEXING, error=None)
                entries = await self._settled(entries, paths)
                paths = self._suspects(entries)
            hints = self._hints = await load_hints(self._root, self._writer, self._hints)
            work = IndexPublication(self._project, self._writer, relink=unfinished, hints=hints,
                                    track=bool(known), keep_text=not (self._root / ".git").exists())
            await self._save(work, known, entries, sorted(entries) if full else paths)
            changed = bool(work.records or work.removed)
            if first or changed:
                await self._publish(work, known)
            if first:
                await work.forget_data((self._files or {}).values())
        except BaseException as error:
            if work is not None:
                # A part of the pass may be saved: the memory of this object is not true now.
                self._files, self._seen = None, {}
            if not isinstance(error, Exception):
                self._status = replace(before, state=IndexState.IDLE)
                raise
            self._status = replace(before, state=IndexState.FAILED, error=str(error))
            return self._status
        self._seen = entries
        self._full_at = time.monotonic() if full else self._full_at
        self._status = replace(
            self._status, state=IndexState.READY, error=None,
            checked_at_epoch_ms=time.time_ns() // 1_000_000)
        if full or changed:
            self._status = replace(self._status, parsed=work.parsed, removed=len(work.removed),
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
            fresh = await asyncio.to_thread(walk_tree, self._root, self._skip)
            rested = all(fresh.get(path) == entries.get(path) for path in paths)
            entries, paths = fresh, self._suspects(fresh)
            if rested:
                break
        return entries

    async def _save(
        self, work: IndexPublication, known: Mapping[str, FileRecord],
        entries: Mapping[str, TreeEntry], paths: Sequence[str],
    ) -> None:
        root = ProjectRoot(self._root)
        async with aclosing(self._pool.read(
            lambda part: read_changed(root, entries, known, part), paths,
        )) as batches:
            async for batch in batches:
                await work.save(batch)
                batch.clear()  # The pool counts these files as gone from memory.
        await work.remove(sorted(known.keys() - entries.keys()))

    async def _publish(self, work: IndexPublication, known: Mapping[str, FileRecord]) -> None:
        revision, (files, symbols, stamp) = await work.finish()
        records = {path: record for path, record in known.items() if path not in work.removed}
        records.update(work.records)
        self._files = records
        self._status = replace(
            self._status, files=files, symbols=symbols, updated_at_epoch_ms=stamp,
            revision=revision,
            skipped=paths_in(records, FileState.SYNTAX_ERROR), unread=paths_in(records, *_UNREAD))
        if self._published is not None:
            self._published(records, revision)
