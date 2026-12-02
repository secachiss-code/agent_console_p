"""K11: FTS research-cache matches are similar, never a false exact hit.

The fixture opens two real project contours through D15. Project A stores one
exact key and two close queries; project B stores the same close text with a
different body. A search term that was never stored as an exact key returns
the close rows with ``match_kind="similar"``. The exact row is also labelled
similar by K11, while only K02 returns it as exact. K02 for the unsaved search
term is a miss, so an FTS result never becomes an exact cache hit.

Boundary checks cover the LIMIT, stable request-hash ties, foreign-project
filtering, and a malformed FTS expression.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.use_cases.read_research_cache import (
    ReadResearchCache,
    ResearchQuery,
    request_hash,
)
from application.use_cases.search_research_cache import (
    SearchResearchCache,
    SimilarResearchHit,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.persistence.research_cache_store import SqliteResearchCacheStore

_PROJECT_A = "prj_k11_a"
_PROJECT_B = "prj_k11_b"
_SEARCH_QUERY = "sqlite index"
_EXACT_QUERY = "sqlite index tuning"
_CLOSE_ONE = "sqlite index strategy for large tables"
_CLOSE_TWO = "sqlite index tuning for large tables"

_INSERT_CACHE = " ".join(
    (
        "INSERT INTO search_cache (",
        "request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.project_ids:
            object.__setattr__(self, "project_ids", frozenset({self.project_id}))


@dataclass
class _FakeCache:
    """A deliberately leaky gateway used for the deterministic boundary."""

    project_id: str
    hits: tuple[SimilarResearchHit, ...]
    calls: int = 0

    def lookup_fts(
        self,
        query: str,
        *,
        limit: int = 100,
    ) -> tuple[SimilarResearchHit, ...]:
        _ = (query, limit)
        self.calls += 1
        return self.hits


@pytest.mark.thread_unsafe
def test_close_queries_are_similar_and_exact_lookup_stays_with_k02(tmp_path: Path) -> None:
    asyncio.run(_similar_and_exact(tmp_path))


@pytest.mark.thread_unsafe
def test_fts_is_project_scoped_bounded_and_deterministic(tmp_path: Path) -> None:
    asyncio.run(_scope_and_limit(tmp_path))


def test_project_filter_and_limit_are_applied_before_returning_ties() -> None:
    foreign = _hit("zzz_foreign", score=-100.0, project_id=_PROJECT_B)
    tie_b = _hit("bbb", score=1.0)
    tie_a = _hit("aaa", score=1.0)
    tie_c = _hit("ccc", score=1.0)
    cache = _FakeCache(_PROJECT_A, (foreign, tie_c, tie_b, tie_a, tie_c))

    hits = SearchResearchCache(cache).search_similar(_Principal(_PROJECT_A), "sqlite", 2)

    assert [hit.request_hash for hit in hits] == ["aaa", "bbb"]
    assert all(hit.project_id != _PROJECT_B for hit in hits)
    assert all(hit.match_kind == "similar" for hit in hits)


def test_foreign_principal_query_and_limit_are_refused_before_sql() -> None:
    cache = _FakeCache(_PROJECT_B, (_hit("own", score=0.0),))
    use_case = SearchResearchCache(cache)

    with pytest.raises(AconsoleError) as foreign:
        _ = use_case.search_similar(_Principal(_PROJECT_A), "sqlite", 10)
    assert foreign.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert cache.calls == 0

    with pytest.raises(AconsoleError) as empty:
        _ = use_case.search_similar(_Principal(_PROJECT_B), "   ", 10)
    assert empty.value.code == ErrorCode.INVALID_PARAMS
    assert empty.value.details["check"] == "query"

    with pytest.raises(AconsoleError) as bad_limit:
        _ = use_case.search_similar(_Principal(_PROJECT_B), "sqlite", 0)
    assert bad_limit.value.code == ErrorCode.INVALID_PARAMS
    assert bad_limit.value.details["check"] == "limit"
    assert cache.calls == 0


async def _similar_and_exact(tmp_path: Path) -> None:
    registry, paths, runtime_dir = _registry(tmp_path)
    resources = await _open_both(registry, paths)
    try:
        a = resources[_PROJECT_A]
        b = resources[_PROJECT_B]
        exact_key = request_hash(_PROJECT_A, _exact_query())
        close_one_key = request_hash(_PROJECT_A, _close_one())
        close_two_key = request_hash(_PROJECT_A, _close_two())

        await _insert(a, exact_key, _EXACT_QUERY, "Exact tuning answer.")
        await _insert(a, close_one_key, _CLOSE_ONE, "Strategy answer.")
        await _insert(a, close_two_key, _CLOSE_TWO, "Close tuning answer.")
        await _insert(b, close_one_key, _CLOSE_ONE, "Foreign project answer.")

        use_case = SearchResearchCache(_reader(a))
        hits = use_case.search_similar(_Principal(_PROJECT_A), _SEARCH_QUERY, 10)

        assert {hit.request_hash for hit in hits} == {
            exact_key,
            close_one_key,
            close_two_key,
        }
        assert all(hit.match_kind == "similar" for hit in hits)
        assert all(hit.project_id == _PROJECT_A for hit in hits)
        assert all(hit.ref == hit.request_hash for hit in hits)
        assert all(hit.query_text != _SEARCH_QUERY for hit in hits)
        assert "Foreign project answer." not in {hit.response_markdown for hit in hits}
        assert hits == use_case.search_similar(_Principal(_PROJECT_A), _SEARCH_QUERY, 10)

        # The unsaved search term is not an exact cache hit; only K02 owns it.
        assert ReadResearchCache(_reader(a)).read_exact(
            _PROJECT_A,
            ResearchQuery(text=_SEARCH_QUERY),
            1_000_000,
        ) is None

        # The exact row is still retrievable exactly through K02, while K11
        # labels that same row similar.
        exact = ReadResearchCache(_reader(a)).read_exact(
            _PROJECT_A,
            _exact_query(),
            1_000_000,
        )
        assert exact is not None
        assert exact.match_kind == "exact"
        assert exact.request_hash == exact_key
        assert exact.response_markdown == "Exact tuning answer."
        exact_from_fts = next(hit for hit in hits if hit.request_hash == exact_key)
        assert exact_from_fts.match_kind == "similar"

        # K02 never falls back to FTS for the unsaved partial query.
        assert ReadResearchCache(_reader(a)).read_exact(
            _PROJECT_A,
            ResearchQuery(text=_SEARCH_QUERY),
            1_000_000,
        ) is None
    finally:
        await _close(registry, paths, runtime_dir)


async def _scope_and_limit(tmp_path: Path) -> None:
    registry, paths, runtime_dir = _registry(tmp_path)
    resources = await _open_both(registry, paths)
    try:
        a = resources[_PROJECT_A]
        b = resources[_PROJECT_B]
        for number, query in enumerate(
            (
                _CLOSE_ONE,
                _CLOSE_TWO,
                "sqlite index maintenance",
                "sqlite index planner",
            )
        ):
            key = request_hash(_PROJECT_A, _research_query(query))
            await _insert(a, key, query, f"Own answer {number}.")
        foreign_key = request_hash(_PROJECT_B, _research_query(_CLOSE_ONE))
        await _insert(b, foreign_key, _CLOSE_ONE, "Foreign answer.")

        use_case_a = SearchResearchCache(_reader(a))
        use_case_b = SearchResearchCache(_reader(b))
        all_a = use_case_a.search_similar(_Principal(_PROJECT_A), _SEARCH_QUERY, 10)
        all_b = use_case_b.search_similar(_Principal(_PROJECT_B), _SEARCH_QUERY, 10)

        assert len(all_a) == 4
        assert all(hit.project_id == _PROJECT_A for hit in all_a)
        assert all("Foreign answer." != hit.response_markdown for hit in all_a)
        assert [hit.request_hash for hit in all_b] == [foreign_key]

        bounded = use_case_a.search_similar(_Principal(_PROJECT_A), _SEARCH_QUERY, 2)
        assert len(bounded) == 2
        assert bounded == all_a[:2]
        assert use_case_a.search_similar(_Principal(_PROJECT_A), _SEARCH_QUERY, 500) == all_a

        with pytest.raises(AconsoleError) as malformed:
            _ = use_case_a.search_similar(_Principal(_PROJECT_A), '"', 10)
        assert malformed.value.code == ErrorCode.INVALID_PARAMS
        assert malformed.value.details["kind"] == "invalid_fts_query"
    finally:
        await _close(registry, paths, runtime_dir)


def _hit(
    request_hash_value: str,
    *,
    score: float,
    project_id: str = _PROJECT_A,
) -> SimilarResearchHit:
    return SimilarResearchHit(
        request_hash=request_hash_value,
        query_text=f"query {request_hash_value}",
        project_id=project_id,
        score=score,
    )


def _exact_query() -> ResearchQuery:
    return ResearchQuery(text=_EXACT_QUERY)


def _close_one() -> ResearchQuery:
    return ResearchQuery(text=_CLOSE_ONE)


def _close_two() -> ResearchQuery:
    return ResearchQuery(text=_CLOSE_TWO)


def _research_query(query: str) -> ResearchQuery:
    return ResearchQuery(text=query)


def _registry(tmp_path: Path) -> tuple[ProjectDbRegistry, dict[str, Path], Path]:
    paths: dict[str, Path] = {}
    for project_id in (_PROJECT_A, _PROJECT_B):
        root = tmp_path / project_id
        root.mkdir()
        paths[project_id] = root / "state.db"
    runtime_dir = _runtime_dir(tmp_path)
    return ProjectDbRegistry(paths.__getitem__, runtime_dir), paths, runtime_dir


async def _open_both(
    registry: ProjectDbRegistry,
    paths: dict[str, Path],
) -> dict[str, ProjectResources]:
    return {project_id: await registry.open(project_id) for project_id in paths}


def _reader(resources: ProjectResources) -> SqliteResearchCacheStore:
    return SqliteResearchCacheStore(resources.project_id, resources.read_pool)


async def _insert(
    resources: ProjectResources,
    key: str,
    query_text: str,
    markdown: str,
) -> None:
    def write(connection: sqlite3.Connection) -> None:
        cursor = connection.execute(
            _INSERT_CACHE,
            (key, query_text, "internet", markdown, "[]", 1_000_000, 86_400),
        )
        cursor.close()

    await resources.writer.submit(write)


def _runtime_dir(tmp_path: Path) -> Path:
    shared_memory = Path("/dev/shm")
    if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
        return Path(tempfile.mkdtemp(prefix="aconsole-k11-", dir=shared_memory))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    return runtime


async def _close(
    registry: ProjectDbRegistry,
    paths: dict[str, Path],
    runtime_dir: Path,
) -> None:
    for project_id in paths:
        await registry.close(project_id)
    if runtime_dir.parent == Path("/dev/shm"):
        await asyncio.to_thread(_remove_tree, runtime_dir)


def _remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for child in path.iterdir():
        if child.is_dir():
            _remove_tree(child)
        else:
            child.unlink()
    path.rmdir()
