from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from infrastructure.agents.usage_log_dto import UsageLogKind, UsageLogSource
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.index.project_indexer_dto import IndexState
from infrastructure.persistence.code_index_reads import line_hits
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.project_connection import open_project_reader, open_project_writer
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.usage_source_store import load_sources, save_sources

_PY = "class Greeter:\n    def hello(self) -> str:\n        return 'needle here'\n"
_RS = "pub struct Engine;\nimpl Engine { pub fn run(&self) {} }\n"


async def _index(project: Path, database: Path) -> None:
    upgrade(database)
    writer = SqliteWriterThread(database, connect=open_project_writer)
    writer.start()
    reads = SqliteReadPool(database, size=1, connect=open_project_reader)
    indexer = ProjectIndexer("prj", project, writer, workers=2)
    try:
        first = await indexer.refresh()
        assert first.state is IndexState.READY, first.error
        assert (first.files, first.parsed, first.skipped) == (2, 2, ("broken.py",))
        assert first.symbols > 0
        with reads.connection() as connection:
            hits = line_hits(connection, "prj", "needle")
        assert [(hit["path"], hit["line"], hit["symbol_name"]) for hit in hits] == [
            ("pkg/a.py", 3, "Greeter.hello")]

        again = await indexer.refresh()
        assert (again.parsed, again.removed, again.skipped) == (0, 0, ("broken.py",))

        (project / "pkg" / "a.py").unlink()
        _ = (project / "src" / "b.rs").write_text(_RS + "// changed\n", encoding="utf-8")
        changed = await indexer.refresh()
        assert (changed.files, changed.removed) == (1, 1)
        with reads.connection() as connection:
            assert line_hits(connection, "prj", "needle") == ()
            assert [hit["path"] for hit in line_hits(connection, "prj", "changed")] == ["src/b.rs"]
    finally:
        await indexer.close()
        reads.close()
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_indexer_builds_searches_and_refreshes_incrementally(tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / "pkg").mkdir(parents=True)
    (project / "src").mkdir()
    (project / "node_modules").mkdir()
    _ = (project / "pkg" / "a.py").write_text(_PY, encoding="utf-8")
    _ = (project / "src" / "b.rs").write_text(_RS, encoding="utf-8")
    _ = (project / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    _ = (project / "node_modules" / "skip.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (tmp_path / "data").mkdir()
    asyncio.run(_index(project, tmp_path / "data" / "state.db"))


def test_usage_sources_are_kept_per_session_and_listed_per_project() -> None:
    settings = sqlite3.connect(":memory:")
    _ = settings.execute(
        """CREATE TABLE system_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL,
        rev INTEGER NOT NULL DEFAULT 0, updated_at_epoch_ms INTEGER NOT NULL)""")
    first = UsageLogSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, path="/t/a.jsonl", session_id="s1")
    second = UsageLogSource(kind=UsageLogKind.CODEX_ROLLOUT, path="/c/r.jsonl", session_id="s2")

    assert save_sources(settings, "prj_a", "s1", (first,))
    assert not save_sources(settings, "prj_a", "s1", (first,))
    assert save_sources(settings, "prj_a", "s2", (second,))
    assert save_sources(settings, "prj_ab", "s1", (second,))

    assert load_sources(settings, "prj_a", "s1") == (first,)
    assert load_sources(settings, "prj_a") == (first, second)
    assert load_sources(settings, "prj_b") == ()
