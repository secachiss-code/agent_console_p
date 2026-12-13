"""I06: replace one file's symbols, edges, hashes, and FTS in one transaction."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import cast

import pytest

from infrastructure.index.python_symbol_parser import ParseResult, parse_python
from infrastructure.persistence import code_index_store
from infrastructure.persistence.code_index_store import (
    FileIndex,
    remove_file,
    replace_file,
)
from infrastructure.persistence.migrations.state import upgrade

PROJECT = "prj_i06"
MAIN = "pkg/main.py"
LEAF = "pkg/leaf.py"

LEAF_SOURCE = "def greet():\n    return 1\n"
OLD_SOURCE = "from .leaf import greet\n\ndef legacy():\n    return greet()  # legacyword\n"
NEW_SOURCE = "def fresh():\n    return 2  # freshword\n"


# Connections supplied by pytest fixtures belong to the setup thread.
pytestmark = pytest.mark.thread_unsafe


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    database = tmp_path / "state.db"
    upgrade(database, "0005")
    opened = sqlite3.connect(database)
    try:
        _ = opened.execute("PRAGMA foreign_keys = ON").close()
        yield opened
    finally:
        opened.close()


def _index(path: str, source: str) -> tuple[FileIndex, ParseResult]:
    parsed = parse_python(path, source)
    return (
        FileIndex.from_parse(
            path,
            parsed,
            source=source,
            content_snippet=source,
        ),
        parsed,
    )


def _one_row(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> tuple[object, ...] | None:
    cursor = connection.execute(sql, tuple(parameters))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not isinstance(raw, tuple):
        raise AssertionError("query did not return a row tuple")
    return cast("tuple[object, ...]", raw)


def _all_rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> list[tuple[object, ...]]:
    cursor = connection.execute(sql, tuple(parameters))
    rows: list[tuple[object, ...]] = []
    try:
        while True:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if raw is None:
                return rows
            if not isinstance(raw, tuple):
                raise AssertionError("query did not return row tuples")
            rows.append(cast("tuple[object, ...]", raw))
    finally:
        cursor.close()


def _symbols(connection: sqlite3.Connection, path: str) -> tuple[tuple[str, str], ...]:
    rows = _all_rows(
        connection,
        "SELECT symbol_id, kind FROM code_symbols WHERE file_path = ? ORDER BY symbol_id",
        (path,),
    )
    return tuple((str(row[0]), str(row[1])) for row in rows)


def _edges(connection: sqlite3.Connection) -> tuple[tuple[str, str, str], ...]:
    rows = _all_rows(
        connection,
        " ".join(
            (
                "SELECT src_symbol_id, dst_symbol_id, kind FROM code_edges",
                "ORDER BY src_symbol_id, dst_symbol_id, kind",
            )
        ),
    )
    return tuple((str(row[0]), str(row[1]), str(row[2])) for row in rows)


def _match(connection: sqlite3.Connection, term: str) -> tuple[str, ...]:
    rows = _all_rows(
        connection,
        "SELECT path FROM files_fts WHERE files_fts MATCH ? ORDER BY path",
        (term,),
    )
    return tuple(str(row[0]) for row in rows)


def _fts_rowid(connection: sqlite3.Connection, path: str) -> int | None:
    row = _one_row(
        connection,
        "SELECT rowid FROM files_fts WHERE path = ?",
        (path,),
    )
    return None if row is None else int(cast(int, row[0]))


def _file_row(connection: sqlite3.Connection, path: str) -> tuple[object, ...] | None:
    return _one_row(
        connection,
        " ".join(
            (
                "SELECT language, body_hash, interface_hash, loc",
                "FROM code_files WHERE path = ?",
            )
        ),
        (path,),
    )


def _seed_old_generation(connection: sqlite3.Connection) -> tuple[str, str]:
    leaf_index, leaf_parsed = _index(LEAF, LEAF_SOURCE)
    replace_file(connection, PROJECT, leaf_index)
    leaf_symbol = leaf_parsed.symbols[0].id

    old_index, old_parsed = _index(MAIN, OLD_SOURCE)
    replace_file(connection, PROJECT, old_index)
    old_symbol = next(symbol.id for symbol in old_parsed.symbols if symbol.qualname == "legacy")
    assert _edges(connection) == (
        (
            f"py:{MAIN}:import:greet:1",
            leaf_symbol,
            "imports",
        ),
    )
    assert _match(connection, "legacyword") == (MAIN,)
    return old_symbol, leaf_symbol


def test_replaces_symbols_edges_and_fts_with_a_stable_rowid(
    connection: sqlite3.Connection,
) -> None:
    old_symbol, leaf_symbol = _seed_old_generation(connection)
    before_rowid = _fts_rowid(connection, MAIN)
    before_file = _file_row(connection, MAIN)
    leaf_before = _symbols(connection, LEAF)

    assert old_symbol in {symbol for symbol, _ in _symbols(connection, MAIN)}
    assert before_rowid is not None
    assert before_file is not None

    new_index, new_parsed = _index(MAIN, NEW_SOURCE)
    replace_file(connection, PROJECT, new_index)

    fresh = next(symbol.id for symbol in new_parsed.symbols if symbol.qualname == "fresh")
    current = _symbols(connection, MAIN)
    assert current == ((fresh, "function"),)
    assert old_symbol not in {symbol for symbol, _ in current}
    assert _edges(connection) == ()
    assert leaf_symbol in {symbol for symbol, _ in _symbols(connection, LEAF)}
    assert _symbols(connection, LEAF) == leaf_before

    assert _match(connection, "freshword") == (MAIN,)
    assert _match(connection, "legacyword") == ()
    assert _fts_rowid(connection, MAIN) == before_rowid

    after_file = _file_row(connection, MAIN)
    assert after_file is not None
    assert after_file[1] == hashlib.sha256(NEW_SOURCE.encode()).hexdigest()
    assert after_file[1] != before_file[1]
    assert after_file[0] == "python"


def test_failure_after_symbols_and_before_fts_restores_the_old_generation(
    connection: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_symbol, _ = _seed_old_generation(connection)
    before_symbols = _symbols(connection, MAIN)
    before_edges = _edges(connection)
    before_file = _file_row(connection, MAIN)
    before_rowid = _fts_rowid(connection, MAIN)
    before_match = _match(connection, "legacyword")

    def fail_fts(
        _connection: sqlite3.Connection,
        _path: str,
        _snippet: str,
        *,
        known: bool,
    ) -> None:
        del known
        raise RuntimeError("injected failure before FTS")

    monkeypatch.setattr(code_index_store, "_replace_fts", fail_fts)

    new_index, new_parsed = _index(MAIN, NEW_SOURCE)
    with pytest.raises(RuntimeError, match="injected failure"):
        replace_file(connection, PROJECT, new_index)

    assert _symbols(connection, MAIN) == before_symbols
    assert old_symbol in {symbol for symbol, _ in before_symbols}
    assert all(symbol != new_parsed.symbols[0].id for symbol, _ in _symbols(connection, MAIN))
    assert _edges(connection) == before_edges
    assert _file_row(connection, MAIN) == before_file
    assert _fts_rowid(connection, MAIN) == before_rowid
    assert _match(connection, "legacyword") == before_match
    assert _match(connection, "freshword") == ()


def test_replacing_a_target_file_keeps_confirmed_incoming_edges(
    connection: sqlite3.Connection,
) -> None:
    _, old_leaf_symbol = _seed_old_generation(connection)
    main_import = f"py:{MAIN}:import:greet:1"

    moved = "# moved declaration\n\ndef greet():\n    return 2  # touched\n"
    moved_index, moved_parsed = _index(LEAF, moved)
    new_leaf_symbol = moved_parsed.symbols[0].id
    assert new_leaf_symbol != old_leaf_symbol

    replace_file(connection, PROJECT, moved_index)

    assert (main_import, new_leaf_symbol, "imports") in _edges(connection)
    assert (main_import, old_leaf_symbol, "imports") not in _edges(connection)
    assert old_leaf_symbol not in {symbol for symbol, _ in _symbols(connection, LEAF)}
    assert _match(connection, "touched") == (LEAF,)


def test_parse_error_keeps_the_previous_generation(
    connection: sqlite3.Connection,
) -> None:
    _ = _seed_old_generation(connection)
    before_symbols = _symbols(connection, MAIN)
    before_edges = _edges(connection)
    before_file = _file_row(connection, MAIN)
    before_rowid = _fts_rowid(connection, MAIN)

    broken = parse_python(MAIN, "def broken(:\n    pass\n")
    assert not broken.is_valid
    replace_file(
        connection,
        PROJECT,
        FileIndex.from_parse(MAIN, broken, source="def broken(:\n    pass\n"),
    )

    assert _symbols(connection, MAIN) == before_symbols
    assert _edges(connection) == before_edges
    assert _file_row(connection, MAIN) == before_file
    assert _fts_rowid(connection, MAIN) == before_rowid
    assert _match(connection, "legacyword") == (MAIN,)


def test_remove_file_drops_fts_symbols_and_dependent_edges(
    connection: sqlite3.Connection,
) -> None:
    _ = _seed_old_generation(connection)
    leaf_before = _symbols(connection, LEAF)

    remove_file(connection, PROJECT, MAIN)

    assert _symbols(connection, MAIN) == ()
    assert _edges(connection) == ()
    assert _file_row(connection, MAIN) is None
    assert _fts_rowid(connection, MAIN) is None
    assert _match(connection, "legacyword") == ()
    assert _symbols(connection, LEAF) == leaf_before
    assert _match(connection, "greet") == (LEAF,)
