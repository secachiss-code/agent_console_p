"""I07: walk reverse code edges for three hops without duplicates."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import cast

import pytest

from application.use_cases.read_blast_radius import (
    BlastSlice,
    ReadBlastRadius,
    SymbolId,
    read,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.code_index_store import (
    CodeSymbol,
    FileIndex,
    replace_file,
    replace_file_index,
)
from infrastructure.persistence.migrations.state import upgrade

PROJECT = "prj_i07"
CHAIN_NODES = ("a", "b", "c", "d", "e", "z")
# Stored edges point consumer -> dependency; ``a -> z`` must stay out.
CHAIN_EDGES = (
    ("b", "a"),
    ("c", "b"),
    ("d", "c"),
    ("e", "d"),
    ("b", "c"),
    ("a", "z"),
)
DIAMOND_NODES = ("a", "b", "c", "d", "e", "f")
DIAMOND_EDGES = (
    ("b", "a"),
    ("c", "a"),
    ("d", "b"),
    ("d", "c"),
    ("c", "b"),
    ("b", "c"),
    ("e", "d"),
    ("f", "e"),
)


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


def _symbol(symbol_id: SymbolId) -> CodeSymbol:
    path = f"pkg/{symbol_id}.py"
    return CodeSymbol(
        symbol_id=symbol_id,
        file_path=path,
        name=symbol_id,
        kind="module",
        line_start=1,
        line_end=1,
    )


def _seed(
    connection: sqlite3.Connection,
    nodes: Sequence[SymbolId],
    edges: Sequence[tuple[SymbolId, SymbolId]],
) -> None:
    """Write one project index through the I06 transaction boundary."""
    for symbol_id in nodes:
        path = f"pkg/{symbol_id}.py"
        replace_file(
            connection,
            PROJECT,
            FileIndex(
                path=path,
                symbols=(_symbol(symbol_id),),
                body_hash=f"body-{symbol_id}",
                language="python",
                content_snippet=f"module {symbol_id}",
            ),
        )
    anchor = nodes[0]
    anchor_path = f"pkg/{anchor}.py"
    replace_file_index(
        connection,
        PROJECT,
        anchor_path,
        (_symbol(anchor),),
        tuple(edges),
        f"body-{anchor}",
        language="python",
        content_snippet=f"module {anchor}",
    )


def _all_rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> list[tuple[object, ...]]:
    cursor = connection.execute(sql, tuple(parameters))
    try:
        raw = cast("list[tuple[object, ...]]", cursor.fetchall())
    finally:
        cursor.close()
    return raw


class _SqliteParentIndex:
    """A project-scoped adapter over ``code_edges`` for the acceptance test.

    The query is deliberately ordered by descending ID: the use case itself
    must establish the stable ascending order of every layer.
    """

    def __init__(self, connection: sqlite3.Connection, project_id: str) -> None:
        self._connection: sqlite3.Connection = connection
        self._project_id: str = project_id
        self.calls: list[tuple[SymbolId, ...]] = []

    def parents(
        self,
        project_id: str,
        symbol_ids: tuple[SymbolId, ...],
    ) -> tuple[SymbolId, ...]:
        assert project_id == self._project_id
        self.calls.append(tuple(symbol_ids))
        if not symbol_ids:
            return ()
        placeholders = ", ".join("?" for _ in symbol_ids)
        rows = _all_rows(
            self._connection,
            " ".join(
                (
                    "SELECT DISTINCT src_symbol_id FROM code_edges",
                    f"WHERE dst_symbol_id IN ({placeholders})",
                    "ORDER BY src_symbol_id DESC",
                )
            ),
            tuple(symbol_ids),
        )
        return tuple(str(row[0]) for row in rows)


class _ScriptedParentIndex:
    """A tiny graph used to prove layer order and in-layer deduplication."""

    def __init__(self, edges: dict[SymbolId, tuple[SymbolId, ...]]) -> None:
        self._edges: dict[SymbolId, tuple[SymbolId, ...]] = edges

    def parents(
        self,
        project_id: str,
        symbol_ids: tuple[SymbolId, ...],
    ) -> tuple[SymbolId, ...]:
        assert project_id == PROJECT
        return tuple(
            parent for symbol_id in symbol_ids for parent in self._edges.get(symbol_id, ())
        )


def test_cycle_and_chain_reach_a_b_c_d_and_never_the_fourth_hop(
    connection: sqlite3.Connection,
) -> None:
    _seed(connection, CHAIN_NODES, CHAIN_EDGES)
    index = _SqliteParentIndex(connection, PROJECT)

    result = ReadBlastRadius(index).read(PROJECT, ("a",))

    assert isinstance(result, BlastSlice)
    assert result.project_id == PROJECT
    assert result.max_hops == 3
    assert result.layers == (("a",), ("b",), ("c",), ("d",))
    assert result.symbols == ("a", "b", "c", "d")
    assert result.dependents == ("b", "c", "d")
    assert result.depth_of("a") == 0
    assert result.depth_of("d") == 3
    assert result.depth_of("e") is None
    assert result.at_depth(4) == ()
    assert "e" not in result
    assert "z" not in result  # a forward dependency is not a consumer
    assert len(result) == len(set(result.symbols)) == 4
    # Depth three is a result layer, not a new frontier.
    assert tuple(index.calls) == (("a",), ("b",), ("c",))


def test_diamond_with_a_cycle_returns_the_shared_vertex_once(
    connection: sqlite3.Connection,
) -> None:
    _seed(connection, DIAMOND_NODES, DIAMOND_EDGES)
    index = _SqliteParentIndex(connection, PROJECT)

    result = ReadBlastRadius(index).read(PROJECT, ("a",))

    assert result.layers == (("a",), ("b", "c"), ("d",), ("e",))
    assert result.symbols == ("a", "b", "c", "d", "e")
    assert result.symbols.count("d") == 1
    assert result.depth_of("d") == 2
    assert result.depth_of("e") == 3
    assert "f" not in result
    assert tuple(index.calls) == (("a",), ("b", "c"), ("d",))


def test_seeds_are_deduplicated_and_layers_are_stable(
    connection: sqlite3.Connection,
) -> None:
    _seed(connection, DIAMOND_NODES, DIAMOND_EDGES)

    result = ReadBlastRadius(_SqliteParentIndex(connection, PROJECT)).read(
        PROJECT,
        ("c", "b", "b"),
        max_hops=1,
    )

    assert result.layers == (("b", "c"), ("d",))
    assert result.seeds == ("b", "c")
    assert result.dependents == ("d",)


def test_reader_order_does_not_leak_into_the_result() -> None:
    graph = _ScriptedParentIndex(
        {
            "a": ("c", "b", "c"),
            "b": ("d",),
            "c": ("d",),
        }
    )

    result = ReadBlastRadius(graph).read(PROJECT, ("a",))

    assert result.layers == (("a",), ("b", "c"), ("d",))


def test_module_level_read_matches_the_use_case(
    connection: sqlite3.Connection,
) -> None:
    _seed(connection, CHAIN_NODES, CHAIN_EDGES)

    expected = ReadBlastRadius(_SqliteParentIndex(connection, PROJECT)).read(PROJECT, ("a",))
    observed = read(PROJECT, ("a",), parents=_SqliteParentIndex(connection, PROJECT))

    assert observed == expected


@pytest.mark.parametrize(
    ("project_id", "seeds", "max_hops", "field"),
    [
        pytest.param("", ("a",), 3, "project_id", id="empty-project"),
        pytest.param("   ", ("a",), 3, "project_id", id="blank-project"),
        pytest.param(PROJECT, ("a",), 0, "max_hops", id="zero-hops"),
        pytest.param(PROJECT, ("a",), 4, "max_hops", id="fourth-hop"),
        pytest.param(PROJECT, ("a",), True, "max_hops", id="boolean-hops"),
        pytest.param(PROJECT, ("",), 3, "symbol_id", id="empty-seed"),
    ],
)
def test_invalid_boundaries_fail_before_reading_edges(
    project_id: str,
    seeds: tuple[str, ...],
    max_hops: int,
    field: str,
) -> None:
    index = _ScriptedParentIndex({})

    with pytest.raises(AconsoleError) as caught:
        _ = ReadBlastRadius(index).read(project_id, seeds, max_hops)

    error = caught.value
    assert error.code == ErrorCode.INVALID_PARAMS
    assert error.category == ErrorCategory.VALIDATION
    assert error.details["field"] == field
