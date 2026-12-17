"""B1: the installed extensions inside a project folder are not part of its inventory.

AConsole develops itself, so its data folder, with ``extensions/``, can lie
inside the open project. The first pass after the change removes the records
that an older version indexed there; a folder of the same name elsewhere stays.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.acceptance.g7.index_rig import IndexRig

from bootstrap.project_analysis import skipped_inside
from infrastructure.index.parse_pool import ParsePool
from infrastructure.index.project_indexer import ProjectIndexer

pytestmark = pytest.mark.thread_unsafe


def test_installed_extensions_leave_the_inventory_and_namesakes_stay(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = IndexRig(tmp_path)
        rig.write("src/app.py", "x = 1\n")
        rig.write("data/extensions/abc/package/runner.py", "y = 2\n")
        rig.write("docs/data/extensions/note.py", "z = 3\n")
        try:
            first = await rig.indexer.refresh()
            assert first.error is None
            assert "data/extensions/abc/package/runner.py" in await rig.records()

            await rig.indexer.close()
            skip = skipped_inside(rig.root, rig.root / "data" / "extensions")
            assert skip == frozenset({"data/extensions"})
            rig.indexer = ProjectIndexer("prj", rig.root, rig.writer, pool=ParsePool(2),
                                         skip=skip)
            again = await rig.indexer.refresh()
            assert again.removed == 1
            assert set(await rig.records()) == {"src/app.py", "docs/data/extensions/note.py"}
        finally:
            await rig.close()

    asyncio.run(scenario())


def test_extensions_outside_or_at_the_root_skip_nothing(tmp_path: Path) -> None:
    assert skipped_inside(tmp_path / "project", tmp_path / "data" / "extensions") == frozenset()
    assert skipped_inside(tmp_path, tmp_path) == frozenset()
