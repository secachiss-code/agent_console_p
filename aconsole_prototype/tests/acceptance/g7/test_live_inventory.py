"""The inventory follows the working tree and never calls old symbols current."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import final

import pytest

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from infrastructure.index import project_indexer
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.index.project_indexer_dto import IndexState
from infrastructure.persistence.code_index_reads import index_counts, line_hits
from infrastructure.persistence.file_inventory_store import (
    counters,
    load_inventory,
    outdated_paths,
)
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


@final
class _Rig:
    def __init__(self, base: Path) -> None:
        self.root = base / "project"
        self.root.mkdir()
        self.database = base / "state.db"
        upgrade(self.database)
        self.writer = SqliteWriterThread(self.database, connect=open_project_writer)
        self.writer.start()
        self.published: list[tuple[frozenset[str], int]] = []
        self.indexer = self.open()

    def open(self) -> ProjectIndexer:
        def published(files: Mapping[str, FileRecord], revision: int) -> None:
            self.published.append((frozenset(files), revision))

        return ProjectIndexer("prj", self.root, self.writer, workers=2, published=published)

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text, encoding="utf-8")

    async def records(self) -> dict[str, FileRecord]:
        return await self.writer.submit(load_inventory)

    async def close(self) -> None:
        await self.indexer.close()
        await self.writer.aclose()


@pytest.mark.thread_unsafe
def test_syntax_error_keeps_old_symbols_marked_as_outdated(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = _Rig(tmp_path)
        rig.write("a.py", "def kept() -> None: ...\n")
        rig.write("notes.md", "text\n")
        first = await rig.indexer.refresh()
        assert (first.state, first.revision, first.skipped) == (IndexState.READY, 1, ())

        rig.write("a.py", "def kept(:\n")
        broken = await rig.indexer.refresh(full=False)
        assert (broken.revision, broken.skipped, broken.files) == (2, ("a.py",), 2)
        assert (await rig.records())["a.py"].state is FileState.SYNTAX_ERROR
        assert await rig.writer.submit(outdated_paths) == {"a.py"}
        hits = await rig.writer.submit(lambda connection: line_hits(connection, "prj", "kept"))
        assert hits[0]["symbol_name"] == "kept"

        rig.write("a.py", "def kept() -> int: ...\n")
        assert (await rig.indexer.refresh(full=False)).skipped == ()
        assert await rig.writer.submit(outdated_paths) == frozenset()
        await rig.close()

    asyncio.run(scenario())


@pytest.mark.thread_unsafe
def test_quiet_pass_publishes_nothing_and_full_pass_finds_hidden_edit(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = _Rig(tmp_path)
        rig.write("a.py", "x = 1\n")
        _ = await rig.indexer.refresh()
        _ = await rig.indexer.refresh(full=False)
        _ = await rig.indexer.refresh()
        assert rig.published == [(frozenset({"a.py"}), 1)]

        # The first pass of a new daemon compares contents, not only metadata.
        await rig.indexer.close()
        before = (rig.root / "a.py").stat()
        rig.write("a.py", "x = 2\n")
        os.utime(rig.root / "a.py", ns=(before.st_atime_ns, before.st_mtime_ns))
        rig.indexer = rig.open()
        assert (await rig.indexer.refresh()).revision == 2
        assert (await rig.writer.submit(counters))[0] == 2
        await rig.close()

    asyncio.run(scenario())


@pytest.mark.thread_unsafe
def test_coverage_names_large_files_and_skips_secrets_and_links(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = _Rig(tmp_path)
        rig.write("a.py", "x = 1\n")
        rig.write("big.py", "#" * (1 << 20) + "\n")
        rig.write(".env", "TOKEN=1\n")
        rig.write("node_modules/skip.py", "x = 1\n")
        (rig.root / "link.py").symlink_to(rig.root / "a.py")
        status = await rig.indexer.refresh()
        assert status.unread == ("big.py",)
        assert set(await rig.records()) == {"a.py", "big.py"}
        (rig.root / "a.py").unlink()
        assert (await rig.indexer.refresh(full=False)).removed == 1
        assert set(await rig.records()) == {"big.py"}
        await rig.close()

    asyncio.run(scenario())


@pytest.mark.thread_unsafe
def test_watch_notices_files_without_a_request(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = _Rig(tmp_path)
        rig.indexer.watch()
        await asyncio.sleep(0.3)
        rig.write("new.py", "x = 1\n")
        async with asyncio.timeout(10):
            while "new.py" not in (rig.published or [(frozenset[str](), 0)])[-1][0]:
                await asyncio.sleep(0.05)
        await rig.close()

    asyncio.run(scenario())


@pytest.mark.thread_unsafe
def test_other_writes_do_not_wait_for_the_first_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new session of a large project must not wait for its whole index."""
    monkeypatch.setattr(project_indexer, "_PORTION_S", 0.0)

    async def scenario() -> None:
        rig = _Rig(tmp_path)
        for number in range(40):
            rig.write(f"m{number}.py", f"def f{number}() -> None: ...\n")

        def progress(connection: sqlite3.Connection) -> tuple[int, int]:
            return index_counts(connection)[0], counters(connection)[0]

        task = rig.indexer.refresh()
        while (seen := await rig.writer.submit(progress))[0] == 0:
            assert not task.done()
        assert seen[0] < 40
        assert seen[1] == 0

        # An interrupted first pass goes on from what it has saved.
        await rig.indexer.close()
        saved = (await rig.writer.submit(progress))[0]
        rig.indexer = rig.open()
        ready = await rig.indexer.refresh()
        assert (ready.state, ready.files, ready.parsed) == (IndexState.READY, 40, 40 - saved)
        assert (ready.revision, len(await rig.records())) == (1, 40)
        await rig.close()

    asyncio.run(scenario())


@pytest.mark.thread_unsafe
def test_a_changed_file_replaces_only_its_own_text(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = _Rig(tmp_path)
        rig.write("a.md", "needle one\n")
        rig.write("b/a.md", "needle two\n")
        _ = await rig.indexer.refresh()
        rig.write("a.md", "needle three\n")
        _ = await rig.indexer.refresh(full=False)

        def lines(connection: sqlite3.Connection) -> list[tuple[object, object]]:
            return sorted((hit["path"], hit["content_snippet"])
                          for hit in line_hits(connection, "prj", "needle"))

        assert await rig.writer.submit(lines) == [
            ("a.md", "needle three"), ("b/a.md", "needle two")]
        await rig.close()

    asyncio.run(scenario())
