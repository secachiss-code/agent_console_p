"""I23: return at most 100 deterministic matches from the confirmed project."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.use_cases.search_code_index import (
    CodeSearchHit,
    SearchCodeIndex,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.code_index_store import (
    CodeSymbol,
    FileIndex,
    ProjectCodeIndex,
    replace_file,
)
from infrastructure.persistence.migrations.state import upgrade

PROJECT_A = "prj_i23_a"
PROJECT_B = "prj_i23_b"
BATCH = "batchtoken"
SHARED_SYMBOL = "only_shared"


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str]


class _ProjectIndexes:
    """Route the application gateway to the connection of the named project."""

    def __init__(self, indexes: Mapping[str, ProjectCodeIndex]) -> None:
        self._indexes: dict[str, ProjectCodeIndex] = dict(indexes)

    def search(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 100,
    ) -> tuple[CodeSearchHit, ...]:
        return self._indexes[project_id].search(project_id, query, limit=limit)


class _LeakyIndex:
    """A deliberately broken gateway that emits a foreign row first."""

    def __init__(self, foreign_first: CodeSearchHit, own: Sequence[CodeSearchHit]) -> None:
        self._foreign_first: CodeSearchHit = foreign_first
        self._own: tuple[CodeSearchHit, ...] = tuple(own)

    def search(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 100,
    ) -> tuple[CodeSearchHit, ...]:
        _ = (project_id, query, limit)
        return (self._foreign_first, *self._own)


# Connections supplied by pytest fixtures belong to the setup thread.
pytestmark = pytest.mark.thread_unsafe


@pytest.fixture
def projects(
    tmp_path: Path,
) -> Iterator[tuple[sqlite3.Connection, sqlite3.Connection]]:
    opened: list[sqlite3.Connection] = []
    try:
        pair: list[sqlite3.Connection] = []
        for name in ("a.db", "b.db"):
            database = tmp_path / name
            upgrade(database, "0005")
            connection = sqlite3.connect(database)
            connection.execute("PRAGMA foreign_keys = ON").close()
            opened.append(connection)
            pair.append(connection)
        yield pair[0], pair[1]
    finally:
        for connection in opened:
            connection.close()


def _index_file(
    connection: sqlite3.Connection,
    project_id: str,
    path: str,
    name: str,
    source: str,
) -> None:
    replace_file(
        connection,
        project_id,
        FileIndex(
            path=path,
            symbols=(
                CodeSymbol(
                    symbol_id=f"py:{path}:{name}",
                    file_path=path,
                    name=name,
                    kind="function",
                    line_start=1,
                    line_end=2,
                ),
            ),
            content_snippet=source,
            source=source,
        ),
    )


def _principal(project_id: str) -> _Principal:
    return _Principal(project_id, frozenset({PROJECT_A, PROJECT_B}))


def _seed(connection_a: sqlite3.Connection, connection_b: sqlite3.Connection) -> None:
    for number in range(150):
        path = f"src/a_{number:03}.py"
        _index_file(
            connection_a,
            PROJECT_A,
            path,
            f"worker_{number}",
            f'def worker_{number}():\n    return "{BATCH}"\n',
        )
    _index_file(
        connection_a,
        PROJECT_A,
        "src/shared.py",
        SHARED_SYMBOL,
        f'def {SHARED_SYMBOL}():\n    return "{BATCH}"\n',
    )
    _index_file(
        connection_b,
        PROJECT_B,
        "src/foreign.py",
        SHARED_SYMBOL,
        f'def {SHARED_SYMBOL}():\n    return "{BATCH} {BATCH} {BATCH}"\n',
    )


def _gateway(
    connection_a: sqlite3.Connection,
    connection_b: sqlite3.Connection,
) -> _ProjectIndexes:
    return _ProjectIndexes(
        {
            PROJECT_A: ProjectCodeIndex(connection_a, PROJECT_A),
            PROJECT_B: ProjectCodeIndex(connection_b, PROJECT_B),
        }
    )


def test_search_is_capped_at_100_and_never_returns_the_other_project(
    projects: tuple[sqlite3.Connection, sqlite3.Connection],
) -> None:
    connection_a, connection_b = projects
    _seed(connection_a, connection_b)
    use_case = SearchCodeIndex(_gateway(connection_a, connection_b))

    hits = use_case.search(_principal(PROJECT_A), BATCH, 150)

    expected = {f"src/a_{number:03}.py" for number in range(150)} | {"src/shared.py"}
    assert len(hits) == 100
    assert all(hit.project_id == PROJECT_A for hit in hits)
    assert {hit.path for hit in hits} <= expected
    assert "src/foreign.py" not in {hit.path for hit in hits}
    assert hits == use_case.search(_principal(PROJECT_A), BATCH, 150)


def test_the_same_symbol_resolves_only_inside_the_asked_project(
    projects: tuple[sqlite3.Connection, sqlite3.Connection],
) -> None:
    connection_a, connection_b = projects
    _seed(connection_a, connection_b)
    gateway = _gateway(connection_a, connection_b)

    from_a = SearchCodeIndex(gateway).search(_principal(PROJECT_A), SHARED_SYMBOL, 10)
    from_b = SearchCodeIndex(gateway).search(_principal(PROJECT_B), SHARED_SYMBOL, 10)

    assert tuple(hit.path for hit in from_a) == ("src/shared.py",)
    assert tuple(hit.path for hit in from_b) == ("src/foreign.py",)


def test_foreign_high_rank_rows_do_not_displace_own_rows() -> None:
    foreign = CodeSearchHit(path="src/foreign.py", rank=-100.0, project_id=PROJECT_B)
    own = tuple(
        CodeSearchHit(path=f"src/own_{number:03}.py", rank=float(number), project_id=PROJECT_A)
        for number in range(120)
    )

    hits = SearchCodeIndex(_LeakyIndex(foreign, own)).search(
        _principal(PROJECT_A),
        BATCH,
        10,
    )

    assert len(hits) == 10
    assert all(hit.project_id == PROJECT_A for hit in hits)
    assert all(hit.path != foreign.path for hit in hits)


def test_a_different_project_id_is_refused_before_sql(
    projects: tuple[sqlite3.Connection, sqlite3.Connection],
) -> None:
    connection_a, connection_b = projects
    _seed(connection_a, connection_b)
    index_a = ProjectCodeIndex(connection_a, PROJECT_A)

    with pytest.raises(AconsoleError) as rejected:
        _ = index_a.search(PROJECT_B, BATCH, limit=10)

    assert rejected.value.code == ErrorCode.SCOPE_VIOLATION
    assert rejected.value.category == ErrorCategory.SECURITY


@pytest.mark.parametrize("query", ['"', "batchtoken AND", "NEAR("])
def test_malformed_match_is_a_safe_typed_error(
    projects: tuple[sqlite3.Connection, sqlite3.Connection],
    query: str,
) -> None:
    connection_a, connection_b = projects
    _seed(connection_a, connection_b)
    use_case = SearchCodeIndex(_gateway(connection_a, connection_b))

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.search(_principal(PROJECT_A), query, 10)

    assert rejected.value.code == ErrorCode.INVALID_PARAMS
    assert rejected.value.category == ErrorCategory.VALIDATION
    assert query not in rejected.value.message
    assert rejected.value.details.get("kind") == "invalid_fts_query"


@pytest.mark.parametrize("query", ["", "   ", "bad\x00query"])
def test_empty_query_is_refused(query: str) -> None:
    with pytest.raises(AconsoleError) as rejected:
        _ = SearchCodeIndex(_ProjectIndexes({})).search(_principal(PROJECT_A), query, 10)

    assert rejected.value.code == ErrorCode.INVALID_PARAMS
    assert rejected.value.details.get("check") == "query"


@pytest.mark.parametrize("limit", [0, -1, True, "10"])
def test_non_positive_or_non_integer_limit_is_refused(limit: int | str | bool) -> None:
    with pytest.raises(AconsoleError) as rejected:
        _ = SearchCodeIndex(_ProjectIndexes({})).search(
            _principal(PROJECT_A),
            BATCH,
            limit,  # pyright: ignore[reportArgumentType]
        )

    assert rejected.value.code == ErrorCode.INVALID_PARAMS
    assert rejected.value.details.get("check") == "limit"
