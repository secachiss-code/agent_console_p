"""K02: exact research cache hit keyed by canonical query identity.

The test opens two project contours through D15, writes ``search_cache`` rows
through each project writer, and reads them through the K02 use case over the
project read pool. It covers the card's boundaries: repeated whitespace is one
key, while a different mode, focus, parameter, project, case, or expired TTL is
a miss. A similar FTS row is visible to FTS but never becomes an exact hit.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from application.use_cases.read_research_cache import (
    CacheHit,
    ReadResearchCache,
    ResearchQuery,
    request_hash,
)
from infrastructure.persistence import concept_revision_codec as codec
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.persistence.research_cache_store import SqliteResearchCacheStore

_PROJECT_A = "prj_k02_a"
_PROJECT_B = "prj_k02_b"
_INSERT_CACHE = " ".join(
    (
        "INSERT INTO search_cache (",
        "request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_MATCH_FTS = "SELECT request_hash FROM search_cache_fts WHERE search_cache_fts MATCH ?"


@pytest.mark.thread_unsafe
def test_whitespace_equivalent_hits_and_mode_project_case_miss(tmp_path: Path) -> None:
    asyncio.run(_whitespace_and_scope(tmp_path))


@pytest.mark.thread_unsafe
def test_ttl_boundary_and_similar_fts_text_are_not_exact_hits(tmp_path: Path) -> None:
    asyncio.run(_ttl_and_fts(tmp_path))


async def _whitespace_and_scope(tmp_path: Path) -> None:
    registry, paths, runtime_dir = _registry(tmp_path)
    resources = await _open_both(registry, paths)
    try:
        a = resources[_PROJECT_A]
        b = resources[_PROJECT_B]
        reader_a = _reader(a, _PROJECT_A)
        reader_b = _reader(b, _PROJECT_B)

        repeated = ResearchQuery(
            text="  SQLite   index\n strategy\tfor   large tables ",
            mode="perplexity_concept",
            focus="internet",
        )
        collapsed = ResearchQuery(
            query="SQLite index strategy for large tables",
            mode="perplexity_concept",
            focus="internet",
        )
        assert request_hash(_PROJECT_A, repeated) == request_hash(_PROJECT_A, collapsed)
        assert request_hash(_PROJECT_A, repeated) != request_hash(_PROJECT_B, repeated)

        key_a = request_hash(_PROJECT_A, repeated)
        await _insert(
            a,
            key_a,
            "SQLite   index strategy for large tables",
            "internet",
            "Use covering indexes for the hot predicate.",
            '[{"url":"https://sqlite.org/queryplanner.html"}]',
            created_at_epoch_ms=1_000_000,
            ttl_seconds=86_400,
        )

        hit = ReadResearchCache(reader_a).read_exact(
            _PROJECT_A,
            collapsed,
            1_000_001,
        )
        assert hit is not None
        assert hit.match_kind == "exact"
        assert hit.project_id == _PROJECT_A
        assert hit.response_markdown == "Use covering indexes for the hot predicate."
        assert hit.mode == "perplexity_concept"
        assert hit.focus_mode == "internet"
        first_source = hit.sources[0]
        assert isinstance(first_source, Mapping)
        assert first_source["url"] == "https://sqlite.org/queryplanner.html"

        different_mode = ResearchQuery(
            text=collapsed.query_text,
            mode="perplexity_deep",
            focus="internet",
        )
        different_focus = ResearchQuery(
            text=collapsed.query_text,
            mode="perplexity_concept",
            focus="scholar",
        )
        different_parameter = ResearchQuery(
            text=collapsed.query_text,
            mode="perplexity_concept",
            focus="internet",
            parameters={"language": "en"},
        )
        different_case = ResearchQuery(
            text="sqlite index strategy for large tables",
            mode="perplexity_concept",
            focus="internet",
        )
        use_case = ReadResearchCache(reader_a)
        assert use_case.read_exact(_PROJECT_A, different_mode, 1_000_001) is None
        assert use_case.read_exact(_PROJECT_A, different_focus, 1_000_001) is None
        assert use_case.read_exact(_PROJECT_A, different_parameter, 1_000_001) is None
        assert use_case.read_exact(_PROJECT_A, different_case, 1_000_001) is None
        assert ReadResearchCache(reader_b).read_exact(_PROJECT_B, collapsed, 1_000_001) is None

        # The project-scoped reader refuses a row that does not match its key.
        foreign = CacheHit(
            request_hash="another-key",
            project_id=_PROJECT_A,
            response_markdown="foreign body",
        )
        assert (
            ReadResearchCache({key_a: foreign}).read_exact(
                _PROJECT_A,
                collapsed,
                1_000_001,
            )
            is None
        )
    finally:
        await _close(registry, paths, runtime_dir)


async def _ttl_and_fts(tmp_path: Path) -> None:
    registry, paths, runtime_dir = _registry(tmp_path)
    resources = await _open_both(registry, paths)
    try:
        a = resources[_PROJECT_A]
        use_case = ReadResearchCache(_reader(a, _PROJECT_A))
        target = ResearchQuery(
            text="sqlite index tuning",
            mode="perplexity_concept",
            focus="internet",
        )
        await _insert(
            a,
            request_hash(_PROJECT_A, target),
            target.query_text,
            target.focus,
            "Expiring answer.",
            "[]",
            created_at_epoch_ms=10_000,
            ttl_seconds=10,
        )

        assert use_case.read_exact(_PROJECT_A, target, 19_999) is not None
        assert use_case.read_exact(_PROJECT_A, target, 20_000) is None

        similar = ResearchQuery(
            text="sqlite index strategy",
            mode="perplexity_concept",
            focus="internet",
        )
        similar_key = request_hash(_PROJECT_A, similar)
        await _insert(
            a,
            similar_key,
            similar.query_text,
            similar.focus,
            "Similar but not exact.",
            "[]",
            created_at_epoch_ms=30_000,
            ttl_seconds=86_400,
        )
        assert _fts_matches(a, "strategy") == (similar_key,)

        uncached = ResearchQuery(
            text="sqlite index",
            mode="perplexity_concept",
            focus="internet",
        )
        assert use_case.read_exact(_PROJECT_A, uncached, 30_001) is None
    finally:
        await _close(registry, paths, runtime_dir)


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


def _reader(resources: ProjectResources, project_id: str) -> SqliteResearchCacheStore:
    return SqliteResearchCacheStore(project_id, resources.read_pool)


async def _insert(
    resources: ProjectResources,
    key: str,
    query_text: str,
    focus: str,
    markdown: str,
    sources_json: str,
    *,
    created_at_epoch_ms: int,
    ttl_seconds: int,
) -> None:
    def write(connection: sqlite3.Connection) -> None:
        cursor = connection.execute(
            _INSERT_CACHE,
            (
                key,
                query_text,
                focus,
                markdown,
                sources_json,
                created_at_epoch_ms,
                ttl_seconds,
            ),
        )
        cursor.close()

    await resources.writer.submit(write)


def _fts_matches(resources: ProjectResources, term: str) -> tuple[str, ...]:
    with resources.read_pool.connection() as connection:
        cursor = connection.execute(_MATCH_FTS, (term,))
        try:
            raw: object = cursor.fetchall()
        finally:
            cursor.close()
    found: list[str] = []
    for row in codec.rows(raw):
        if len(row) == 1 and isinstance(row[0], str):
            found.append(row[0])
    return tuple(found)


def _runtime_dir(tmp_path: Path) -> Path:
    shared_memory = Path("/dev/shm")
    if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
        return Path(tempfile.mkdtemp(prefix="aconsole-k02-", dir=shared_memory))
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
