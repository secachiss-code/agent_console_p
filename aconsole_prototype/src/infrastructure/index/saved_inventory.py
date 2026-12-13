"""Read what an earlier pass has saved, and save a new one in portions."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Mapping, Sequence

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from infrastructure.index.file_parsing import language
from infrastructure.persistence.code_index_reads import indexed_stamps
from infrastructure.persistence.code_index_store import FileIndex, replace_file
from infrastructure.persistence.file_inventory_store import load_inventory


def saved_records(connection: sqlite3.Connection) -> dict[str, FileRecord]:
    """The saved inventory; an index built before revision 0013 counts as parsed."""
    saved = load_inventory(connection)
    if saved:
        return saved
    return {path: FileRecord(path, stamp.digest, stamp.size, FileState.PARSED
                             if language(path) in ("python", "rust", "typescript", "csharp")
                             else FileState.TEXT)
            for path, stamp in indexed_stamps(connection).items()}


def save_portion(
    connection: sqlite3.Connection, project_id: str, parsed: Sequence[FileIndex], seconds: float,
) -> int:
    """Save files for about ``seconds``, at least one; return how many were saved."""
    end = time.monotonic() + seconds
    for count, item in enumerate(parsed, start=1):
        replace_file(connection, project_id, item)
        if time.monotonic() >= end:
            return count
    return len(parsed)


def paths_in(files: Mapping[str, FileRecord], *states: FileState) -> tuple[str, ...]:
    return tuple(sorted(path for path, record in files.items() if record.state in states))
