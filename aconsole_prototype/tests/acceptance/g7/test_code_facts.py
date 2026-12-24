"""The index keeps language, role, function metrics and the history of real changes."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import cast

from tests.acceptance.g7.index_rig import IndexRig

from infrastructure.persistence.code_change_reads import local_patch, recent_changes
from infrastructure.persistence.code_facts_store import set_override
from infrastructure.persistence.code_map_reads import code_map, file_detail

_READER = "def parse(a):\n    if a:\n        return 1\n    return 0\n"


def _read[T](rig: IndexRig, read: Callable[[sqlite3.Connection], T]) -> T:
    connection = sqlite3.connect(rig.database)
    try:
        return read(connection)
    finally:
        connection.close()


async def _scenario(rig: IndexRig) -> None:
    rig.write("src/reader.py", _READER)
    rig.write("src/test_reader.py", "def test_parse():\n    assert True\n")
    rig.write(".github/workflows/ci.yml", "on: push\n")
    rig.write("README.md", "# project\n")
    _ = await rig.indexer.refresh()
    source = _read(rig, lambda c: code_map(c, "source"))
    assert [row["path"] for row in cast(tuple[dict[str, object], ...], source["files"])] == [
        "src/reader.py"]
    role_rows = cast(tuple[dict[str, object], ...], source["roles"])
    roles = {row["role"]: row["files"] for row in role_rows}
    assert roles == {"source": 1, "test": 1, "ci": 1, "docs": 1}
    complex_rows = cast(tuple[dict[str, object], ...], source["complex"])
    assert [row["qualname"] for row in complex_rows] == ["parse"]
    detail = _read(rig, lambda c: file_detail(c, "src/reader.py"))
    assert detail is not None and detail["language"] == "python"
    functions = cast(list[dict[str, object]], detail["functions"])
    assert functions[0]["complexity"] == 2
    assert functions[0]["points"] == [["condition", 2]]
    # The first index is the base: nothing is a change yet.
    assert _read(rig, recent_changes) == []

    rig.write("src/reader.py", _READER.replace("return 0", "return -1"))
    rig.write("src/new.py", "x = 1\n")
    _ = await rig.indexer.refresh()
    changes = _read(rig, recent_changes)
    assert {(row["path"], row["status"]) for row in changes} == {
        ("src/reader.py", "M"), ("src/new.py", "A")}
    first = {row["path"]: row["detected_at_ms"] for row in changes}
    patch = _read(rig, lambda c: local_patch(c, "src/reader.py"))
    assert "-    return 0\n+    return -1\n" in str(patch["diff"])

    # Equal bytes keep the order; going back to the base drops the change.
    _ = await rig.indexer.refresh()
    assert {row["path"]: row["detected_at_ms"] for row in _read(rig, recent_changes)} == first
    rig.write("src/reader.py", _READER)
    _ = await rig.indexer.refresh()
    assert [row["path"] for row in _read(rig, recent_changes)] == ["src/new.py"]

    changed = await rig.writer.submit(lambda c: set_override(c, "src/new.py", "test"))
    assert changed == 1
    tests = _read(rig, lambda c: code_map(c, "test"))
    test_rows = cast(tuple[dict[str, object], ...], tests["files"])
    assert sorted(str(row["path"]) for row in test_rows) == ["src/new.py", "src/test_reader.py"]


def test_code_facts(tmp_path: Path) -> None:
    async def run() -> None:
        rig = IndexRig(tmp_path)
        try:
            await _scenario(rig)
        finally:
            await rig.close()

    asyncio.run(run())
