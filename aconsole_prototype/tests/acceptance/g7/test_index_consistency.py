"""The index holds only bytes of the project and agrees with its records after a failure."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest
from index_rig import IndexRig  # pyright: ignore[reportImplicitRelativeImport]

from domain.analysis.analysis_enums import FileState
from infrastructure.index import index_publication, parse_pool
from infrastructure.index.file_parsing import read_changed
from infrastructure.index.index_publication import IndexPublication
from infrastructure.index.parse_pool import FILES, ParsePool
from infrastructure.index.project_indexer_dto import IndexState
from infrastructure.index.project_root import ProjectRoot
from infrastructure.index.tree_walk import walk_tree
from infrastructure.persistence.analysis_reads import file_links
from infrastructure.persistence.code_index_reads import line_hits
from infrastructure.persistence.file_inventory_store import outdated_paths

pytestmark = pytest.mark.thread_unsafe


def test_a_file_swapped_after_the_walk_is_not_read(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    for name in ("a.py", "b.py"):
        _ = (outside / name).write_text("SECRET = 1\n", encoding="utf-8")
    root = tmp_path / "project"
    (root / "pkg").mkdir(parents=True)
    for name in ("link.py", "pipe.py", "grown.py", "pkg/a.py", "same.py"):
        _ = (root / name).write_text("x = 1\n", encoding="utf-8")
    entries = walk_tree(root)

    (root / "link.py").unlink()
    (root / "link.py").symlink_to(outside / "b.py")
    (root / "pipe.py").unlink()
    os.mkfifo(root / "pipe.py")
    _ = (root / "grown.py").write_text("#" * ((1 << 20) + 1), encoding="utf-8")
    _ = (root / "pkg").rename(tmp_path / "moved")
    (root / "pkg").symlink_to(outside)

    found = {item.record.path: item
             for item in read_changed(ProjectRoot(root), entries, {}, sorted(entries))}
    assert {path: item.record.state for path, item in found.items()} == {
        "link.py": FileState.UNREADABLE, "pipe.py": FileState.UNREADABLE,
        "pkg/a.py": FileState.UNREADABLE, "grown.py": FileState.TOO_LARGE,
        "same.py": FileState.PARSED}
    assert all(not item.text for path, item in found.items() if path != "same.py")
    with pytest.raises(OSError, match="leaves the project"):
        _ = ProjectRoot(root).read("../outside/a.py", 10)


@pytest.mark.parametrize("reopen", [False, True])
def test_a_reverted_file_is_indexed_again_after_a_cut_off_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reopen: bool,
) -> None:
    async def scenario() -> None:
        rig = IndexRig(tmp_path)
        rig.write("a.py", "before = 1\n")
        rig.write("b.py", "other = 1\n")
        assert (await rig.indexer.refresh()).revision == 1

        async def broken(_: IndexPublication) -> None:
            raise sqlite3.OperationalError("disk I/O error")

        rig.write("a.py", "during = 1\n")
        with monkeypatch.context() as patch:
            patch.setattr(IndexPublication, "finish", broken)
            assert (await rig.indexer.refresh()).state is IndexState.FAILED
        # The file and its record were saved together, so neither misleads the other.
        assert await rig.writer.submit(outdated_paths) == frozenset()

        rig.write("a.py", "before = 1\n")
        if reopen:
            await rig.indexer.close()
            rig.indexer = rig.open()
        ready = await rig.indexer.refresh()
        assert (ready.state, ready.revision, ready.parsed) == (IndexState.READY, 2, 1)
        assert await rig.writer.submit(lambda connection: (
            line_hits(connection, "prj", "during"),
            len(line_hits(connection, "prj", "before")))) == ((), 1)
        await rig.close()

    asyncio.run(scenario())


def test_an_old_database_with_different_hashes_is_repaired(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = IndexRig(tmp_path)
        rig.write("a.py", "right = 1\n")
        rig.write("gone.py", "gone = 1\n")
        _ = await rig.indexer.refresh()
        await rig.indexer.close()

        def spoil(connection: sqlite3.Connection) -> None:
            connection.execute("UPDATE code_files SET body_hash = 'x' WHERE path = 'a.py'").close()
            connection.execute("UPDATE files_fts SET content_snippet = 'wrong'").close()
            connection.execute("DELETE FROM file_inventory WHERE path = 'gone.py'").close()

        await rig.writer.submit(spoil)
        (rig.root / "gone.py").unlink()
        rig.indexer = rig.open()
        ready = await rig.indexer.refresh()
        assert (ready.files, ready.parsed, ready.removed) == (1, 1, 1)
        assert await rig.writer.submit(outdated_paths) == frozenset()
        assert await rig.writer.submit(lambda connection: (
            line_hits(connection, "prj", "wrong"),
            len(line_hits(connection, "prj", "right")))) == ((), 1)
        await rig.close()

    asyncio.run(scenario())


async def _links(rig: IndexRig, path: str) -> list[str]:
    _ = await rig.indexer.refresh(full=False)
    found = await rig.writer.submit(lambda connection: file_links(connection, path))
    return [item.path for item in found if item.direction == "out"]


@pytest.mark.parametrize(("user", "text", "note", "target", "declared", "renamed"), [
    ("App.cs", "using Lib.Core;\nclass App {}\n", "// note\n", "z/Core.cs",
     "namespace Lib.Core;\nclass First {}\n", "namespace Lib.Core;\nclass Renamed {}\n"),
    ("src/app.rs", "use crate::core::Engine;\npub fn run() {}\n", "// note\n", "src/core.rs",
     "pub struct Engine;\npub fn first() {}\n", "pub struct Engine;\npub fn renamed() {}\n"),
    ("app.py", "from lib.core import first\n", "# note\n", "lib/core.py",
     "def first() -> None: ...\n", "def renamed() -> None: ...\n"),
])
def test_links_follow_both_ends(
    tmp_path: Path, user: str, text: str, note: str, target: str, declared: str, renamed: str,
) -> None:
    async def scenario() -> None:
        rig = IndexRig(tmp_path)
        rig.write(user, text)
        rig.write("other.md", "text\n")
        _ = await rig.indexer.refresh()
        assert await _links(rig, user) == []
        rig.write(target, declared)
        assert await _links(rig, user) == [target]
        rig.write(user, note + text)
        assert await _links(rig, user) == [target]
        rig.write(target, renamed)
        assert await _links(rig, user) == [target]
        (rig.root / target).unlink()
        assert await _links(rig, user) == []
        rig.write(target, declared)
        assert await _links(rig, user) == [target]
        await rig.close()

    asyncio.run(scenario())


def test_another_file_takes_over_a_namespace(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = IndexRig(tmp_path)
        rig.write("App.cs", "using Lib;\nclass App {}\n")
        rig.write("One.cs", "namespace Lib;\nclass One {}\n")
        rig.write("Two.cs", "namespace Lib;\nclass Two {}\n")
        assert await _links(rig, "App.cs") == ["One.cs"]
        rig.write("One.cs", "namespace Elsewhere;\nclass One {}\n")
        assert await _links(rig, "App.cs") == ["Two.cs"]
        await rig.close()

    asyncio.run(scenario())


def test_links_are_drawn_after_a_cut_off_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        rig = IndexRig(tmp_path)
        rig.write("App.cs", "using Lib;\nclass App {}\n")
        _ = await rig.indexer.refresh()

        async def broken(_: IndexPublication) -> None:
            raise RuntimeError("stopped")

        rig.write("Lib.cs", "namespace Lib;\nclass One {}\n")
        with monkeypatch.context() as patch:
            patch.setattr(IndexPublication, "finish", broken)
            _ = await rig.indexer.refresh()
        await rig.indexer.close()
        rig.indexer = rig.open()
        ready = await rig.indexer.refresh()
        assert (ready.parsed, ready.revision) == (0, 2)
        assert await _links(rig, "App.cs") == ["Lib.cs"]
        await rig.close()

    asyncio.run(scenario())


def test_two_projects_share_one_limit_of_files_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert parse_pool.FILES == FILES == 64
    monkeypatch.setattr(index_publication, "_PORTION_S", 0.0)

    async def scenario() -> None:
        pool = ParsePool(8)
        taken: list[int] = []
        held = 0

        def work(paths: Sequence[str]) -> list[str]:
            taken.extend(1 for _ in paths)
            return list(paths)

        async def consume(name: str) -> int:
            nonlocal held
            count = 0
            async for batch in pool.read(work, [f"{name}{number}" for number in range(500)]):
                held += len(batch)
                assert held <= FILES
                # Nothing beyond the limit is read ahead of the writer either.
                assert len(taken) - written[0] <= FILES
                await asyncio.sleep(0.001)
                held -= len(batch)
                written[0] += len(batch)
                count += len(batch)
            return count

        written = [0]
        async with asyncio.timeout(30):
            assert await asyncio.gather(consume("a"), consume("b")) == [500, 500]
        # A reader that gives up returns its places.
        reader = pool.read(work, [str(number) for number in range(200)])
        _ = await anext(reader)
        await reader.aclose()
        written = [len(taken)]
        async with asyncio.timeout(30):
            count = 0
            async for batch in pool.read(work, [str(number) for number in range(200)]):
                count += len(batch)
            assert count == 200
        pool.close()

    asyncio.run(scenario())
