"""Build and refresh one project's code index from its working tree.

A pass scans the tree, parses changed files on a thread pool and writes each
batch through the project writer. Parsing is CPU-bound Python (``ast``) and
tree-sitter walks; on CPython 3.15t without the GIL the pool runs it on all
cores in this process. Tree-sitter grammars that still need the GIL stay
behind ``tree_sitter_gate.parse_lock`` (see ``docs/09_FREE_THREADING.md``).
Only one pass runs at a time; a second request joins the running one. ``watch``
repeats the pass while the project is open, so the index follows the files.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import final

from application.context.python_symbol_parser import ParseResult, parse_python
from infrastructure.index.csharp_symbol_parser import parse_csharp
from infrastructure.index.csharp_symbol_parser import resolve_local_imports as resolve_cs
from infrastructure.index.file_scanner import TEXT_LANGUAGES, FileStamp, scan
from infrastructure.index.project_indexer_dto import IndexState, IndexStatus
from infrastructure.index.rust_symbol_parser import parse_rust
from infrastructure.index.rust_symbol_parser import resolve_local_imports as resolve_rs
from infrastructure.index.typescript_symbol_parser import parse_typescript
from infrastructure.persistence.code_index_reads import index_counts, indexed_stamps
from infrastructure.persistence.code_index_store import FileIndex, remove_file, replace_file
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_BATCH = 100
_WATCH_S = 30.0
_WATCH_SHARE = 20  # a pass may take at most 1/20 of the time
_LANGUAGES = {".py": "python", ".rs": "rust", ".ts": "typescript", ".tsx": "typescript",
              ".cs": "csharp"}

type _Parsed = tuple[FileStamp, bytes, ParseResult]


def _language(path: str) -> str:
    suffix = Path(path).suffix
    return _LANGUAGES.get(suffix) or TEXT_LANGUAGES.get(suffix.lower(), "")


@final
class ProjectIndexer:
    """Owns the background index pass of one open project."""

    def __init__(
        self, project_id: str, root: Path, writer: SqliteWriterThread,
        *, workers: int | None = None,
    ) -> None:
        self._project = project_id
        self._root = root
        self._writer = writer
        self._workers = workers or os.process_cpu_count() or 1
        self._status = IndexStatus(IndexState.IDLE)
        self._task: asyncio.Task[IndexStatus] | None = None
        self._watch: asyncio.Task[None] | None = None

    @property
    def status(self) -> IndexStatus:
        return self._status

    def refresh(self) -> asyncio.Task[IndexStatus]:
        """Start a pass, or return the one that is already running."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"index-{self._project}")
        return self._task

    def watch(self) -> None:
        """Index now and keep the index fresh until ``close``."""
        if self._watch is None or self._watch.done():
            self._watch = asyncio.create_task(self._repeat(), name=f"index-watch-{self._project}")
        else:
            _ = self.refresh()

    async def _repeat(self) -> None:
        while True:
            _ = await asyncio.shield(self.refresh())
            spent = (self._status.duration_ms or 0) / 1000
            await asyncio.sleep(max(_WATCH_S, spent * _WATCH_SHARE))

    async def close(self) -> None:
        for task in (self._watch, self._task):
            if task is not None and not task.done():
                _ = task.cancel()
                _ = await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> IndexStatus:
        started = time.monotonic()
        self._status = replace(self._status, state=IndexState.INDEXING, error=None)
        try:
            previous = await self._writer.submit(indexed_stamps)
            delta = await asyncio.to_thread(scan, self._root, previous, broad=True)
            parsed, skipped = await asyncio.to_thread(self._parse_all, delta.updated)
            for offset in range(0, len(parsed), _BATCH):
                batch = parsed[offset:offset + _BATCH]
                await self._writer.submit(lambda connection, b=batch: self._write(connection, b))
            if delta.removed:
                removed = delta.removed
                await self._writer.submit(lambda connection: self._remove(connection, removed))
            files, symbols, stamp = await self._writer.submit(index_counts)
        except asyncio.CancelledError:
            self._status = replace(self._status, state=IndexState.IDLE)
            raise
        except Exception as error:  # noqa: BLE001 - reported to the panel, not raised
            self._status = replace(self._status, state=IndexState.FAILED, error=str(error))
            return self._status
        self._status = IndexStatus(
            IndexState.READY, files=files, symbols=symbols, parsed=len(parsed),
            removed=len(delta.removed), skipped=skipped, updated_at_epoch_ms=stamp,
            checked_at_epoch_ms=time.time_ns() // 1_000_000,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return self._status

    def _parse_all(self, stamps: Sequence[FileStamp]) -> tuple[list[_Parsed], tuple[str, ...]]:
        with ThreadPoolExecutor(self._workers, thread_name_prefix="index") as pool:
            results = list(pool.map(self._parse_one, stamps))
        parsed = [item for item in results if item is not None and item[2].is_valid]
        skipped = tuple(stamp.path for stamp, item in zip(stamps, results, strict=True)
                        if item is None or not item[2].is_valid)
        records = {stamp.path: result for stamp, _, result in parsed}
        rust = {path: item for path, item in records.items() if path.endswith(".rs")}
        csharp = {path: item for path, item in records.items() if path.endswith(".cs")}
        resolved = {**records, **resolve_rs(rust), **resolve_cs(csharp)}
        return [(stamp, source, resolved[stamp.path]) for stamp, source, _ in parsed], skipped

    def _parse_one(self, stamp: FileStamp) -> _Parsed | None:
        try:
            source = (self._root / stamp.path).read_bytes()
        except OSError:
            return None
        path = stamp.path
        if path.endswith(".py"):
            result = parse_python(path, source.decode("utf-8", "replace"))
        elif path.endswith(".rs"):
            result = parse_rust(path, source)
        elif path.endswith((".ts", ".tsx")):
            result = parse_typescript(path, source)
        elif path.endswith(".cs"):
            result = parse_csharp(path, source)
        else:
            result = ParseResult(path, (), (), ())
        return stamp, source, result

    def _write(self, connection: sqlite3.Connection, batch: Sequence[_Parsed]) -> None:
        for stamp, source, result in batch:
            replace_file(connection, self._project, FileIndex.from_parse(
                stamp.path, result, language=_language(stamp.path),
                source=source, content_snippet=source.decode("utf-8", "replace"),
                body_hash=stamp.digest,
            ))

    def _remove(self, connection: sqlite3.Connection, paths: Sequence[str]) -> None:
        for path in paths:
            remove_file(connection, self._project, path)
