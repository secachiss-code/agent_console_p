"""Read what an earlier pass has saved, and distrust whatever does not agree."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from infrastructure.persistence.code_facts_store import missing_facts
from infrastructure.persistence.code_index_reads import indexed_stamps
from infrastructure.persistence.file_inventory_store import counters, load_inventory, unfinished


@dataclass(frozen=True, slots=True)
class SavedInventory:
    files: dict[str, FileRecord]
    unfinished: bool
    """An earlier pass has saved files without publishing them."""
    revision: int


def saved_inventory(connection: sqlite3.Connection) -> SavedInventory:
    """A record without a digest is read again: its symbols belong to other bytes.

    The same holds for a file that only the code index knows. A file that does not
    parse keeps the symbols of an earlier version, so its digests differ rightly.
    A file indexed before its language, role and metrics were kept is read again too.
    """
    missing = missing_facts(connection)
    indexed = {path: "" if path in missing else stamp.digest
               for path, stamp in indexed_stamps(connection).items()}
    files = {path: replace(record, digest="") if record.state in _INDEXED
             and indexed.get(path) != record.digest else record
             for path, record in load_inventory(connection).items()}
    for path in indexed.keys() - files.keys():
        files[path] = FileRecord(path, "", 0, FileState.TEXT)
    return SavedInventory(files, unfinished(connection), counters(connection)[0])


def paths_in(files: Mapping[str, FileRecord], *states: FileState) -> tuple[str, ...]:
    return tuple(sorted(path for path, record in files.items() if record.state in states))


_INDEXED = (FileState.PARSED, FileState.TEXT)
