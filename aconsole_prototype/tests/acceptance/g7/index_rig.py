"""One indexed project folder with its database."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import final

from domain.analysis.analysis_dto import FileRecord
from infrastructure.index.parse_pool import ParsePool
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.persistence.file_inventory_store import load_inventory
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


@final
class IndexRig:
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

        return ProjectIndexer("prj", self.root, self.writer, pool=ParsePool(2), published=published)

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text, encoding="utf-8")

    async def records(self) -> dict[str, FileRecord]:
        return await self.writer.submit(load_inventory)

    async def close(self) -> None:
        await self.indexer.close()
        await self.writer.aclose()
