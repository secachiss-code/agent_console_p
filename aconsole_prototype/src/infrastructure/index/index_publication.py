"""Save one index pass in short transactions and publish it under one revision.

Each transaction holds complete files: symbols, search text, imports and the
inventory record. Wherever a pass stops, the saved files agree with their
records, and ``unfinished`` tells the next pass to draw the links and publish.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Callable, Sequence
from typing import final

from domain.analysis.analysis_dto import FileRecord
from infrastructure.index.file_parsing import ParsedFile, language
from infrastructure.index.project_links import resolve
from infrastructure.persistence.code_index_reads import index_counts
from infrastructure.persistence.code_index_store import FileIndex, remove_file, replace_file
from infrastructure.persistence.code_link_store import (
    declarations,
    link,
    load_links,
    save_links,
)
from infrastructure.persistence.file_inventory_store import (
    begin_changes,
    counters,
    delete_record,
    publish,
    save_record,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PORTION_S = 0.1  # how long one commit of the index may hold the writer
_MANY = 500  # changed files after which all links are drawn again


@final
class IndexPublication:
    def __init__(self, project_id: str, writer: SqliteWriterThread, *, relink: bool) -> None:
        """``relink``: an earlier pass was cut off, so any link may be out of date."""
        self._project = project_id
        self._writer = writer
        self._relink = relink
        self._declared: set[str] = set()
        self.records: dict[str, FileRecord] = {}
        self.removed: set[str] = set()
        self.parsed = 0

    async def save(self, files: list[ParsedFile]) -> None:
        self.records.update((item.record.path, item.record) for item in files)
        self.parsed += sum(item.result is not None for item in files)
        await self._portions(files, self._save)

    async def remove(self, paths: Sequence[str]) -> None:
        self.removed.update(paths)
        await self._portions(paths, self._remove)

    async def finish(self) -> tuple[int, tuple[int, int, int | None]]:
        """Return the revision with the files, the symbols and the time of the index."""
        fresh = bool(self._relink or self.records or self.removed)
        if fresh:
            changed = self.records.keys() | self.removed
            everything = self._relink or len(changed) > _MANY
            links = await self._writer.submit(lambda connection: load_links(
                connection, None if everything else changed, self._declared))
            ends: dict[str, str | None] = {}

            def draw(connection: sqlite3.Connection, item: tuple[str, str | None], _: int) -> None:
                link(connection, *item, ends)

            await self._portions(await asyncio.to_thread(resolve, links), draw)

        def commit(connection: sqlite3.Connection) -> tuple[int, tuple[int, int, int | None]]:
            revision = counters(connection)[0]
            if fresh or revision == 0:
                revision = publish(connection)
            return revision, index_counts(connection)

        return await self._writer.submit(commit)

    async def _portions[T](
        self, items: Sequence[T], write: Callable[[sqlite3.Connection, T, int], None],
    ) -> None:
        start = 0

        def portion(connection: sqlite3.Connection) -> int:
            end = time.monotonic() + _PORTION_S
            revision = begin_changes(connection)
            for count, item in enumerate(items[start:], start=1):
                write(connection, item, revision)
                if time.monotonic() >= end:
                    return count
            return len(items) - start

        while start < len(items):
            start += await self._writer.submit(portion)

    def _save(self, connection: sqlite3.Connection, item: ParsedFile, revision: int) -> None:
        path, result = item.record.path, item.result
        if result is not None:
            kind = language(path)
            before = declarations(connection, path)
            replace_file(connection, self._project, FileIndex.from_parse(
                path, result, language=kind, content_snippet=item.text,
                body_hash=item.record.digest))
            save_links(connection, path, kind, result)
            if declarations(connection, path) != before:
                self._declared.add(kind)
        save_record(connection, item.record, revision)

    def _remove(self, connection: sqlite3.Connection, path: str, _: int) -> None:
        remove_file(connection, self._project, path)
        delete_record(connection, path)
        self._declared.add(language(path))
