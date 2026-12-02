"""SQLite reader for the exact and similar research-cache lookups.

The reader is bound to one project's published read pool. The exact request
hash already contains the project scope, so the K02 lookup is a single
primary-key read of ``search_cache``. The FTS join serves K11: because the
reader owns one project's database, the MATCH runs against that project before
``LIMIT``. The returned rows carry the project id; the application use cases
compare it with the caller's project before returning a row.
"""

from __future__ import annotations

import sqlite3
from typing import final

from application.use_cases.read_research_cache import CacheHit
from application.use_cases.search_research_cache import SimilarResearchHit
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence import concept_revision_codec as codec
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

_SELECT_EXACT = """
SELECT request_hash, query_text, focus_mode, response_markdown, sources_json,
       created_at_epoch_ms, ttl_seconds
FROM search_cache
WHERE request_hash = ?
LIMIT 1
""".strip()

_SELECT_SIMILAR = """
SELECT s.request_hash, s.query_text, s.focus_mode, s.response_markdown,
       s.sources_json, s.created_at_epoch_ms, s.ttl_seconds,
       bm25(search_cache_fts) AS score
FROM search_cache_fts
JOIN search_cache AS s ON s.request_hash = search_cache_fts.request_hash
WHERE search_cache_fts MATCH ?
ORDER BY score, s.request_hash
LIMIT ?
""".strip()


@final
class SqliteResearchCacheStore:
    """Project-scoped exact cache reader over one ``SqliteReadPool``."""

    def __init__(self, project_id: str, reads: SqliteReadPool) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._reads: SqliteReadPool = reads

    @property
    def project_id(self) -> str:
        """The project this reader may return rows for."""
        return self._project_id

    def read(self, request_hash: str) -> CacheHit | None:
        """Return the committed cache row for ``request_hash``, if present."""
        with self._reads.connection() as connection:
            cursor = connection.execute(_SELECT_EXACT, (request_hash,))
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        if not codec.is_row(raw) or len(raw) != 7:
            return None
        return CacheHit(
            request_hash=codec.text(raw[0]),
            project_id=self._project_id,
            query_text=codec.text(raw[1]),
            focus_mode=codec.text(raw[2]),
            response_markdown=codec.text(raw[3]),
            sources=codec.sources_from_json(codec.text(raw[4])),
            created_at_epoch_ms=codec.integer(raw[5]),
            ttl_seconds=codec.integer(raw[6]),
        )

    def lookup_fts(
        self,
        query: str,
        *,
        limit: int = 100,
    ) -> tuple[SimilarResearchHit, ...]:
        """Return bounded FTS matches from this project, labelled similar.

        The MATCH expression is one bound parameter. The join keeps only rows
        that still exist in ``search_cache``, so deleted or replaced entries do
        not survive through a stale FTS row. Ordering is total: lower ``bm25``
        score first, then the stable request hash. This method only reads; it
        never refreshes a TTL or writes an exact cache entry.
        """
        expression = query.strip()
        if not expression:
            raise ValueError("research cache query must not be empty")
        if limit < 1:
            raise ValueError("research cache limit must be positive")
        try:
            with self._reads.connection() as connection:
                cursor = connection.execute(_SELECT_SIMILAR, (expression, limit))
                try:
                    raw: object = cursor.fetchall()
                finally:
                    cursor.close()
        except sqlite3.Error as error:
            raise _fts_error(self._project_id, error) from error
        hits: list[SimilarResearchHit] = []
        for row in codec.rows(raw):
            if len(row) != 8:
                continue
            score = row[7]
            if not isinstance(score, (int, float)) or isinstance(score, bool):
                continue
            hits.append(
                SimilarResearchHit(
                    request_hash=codec.text(row[0]),
                    project_id=self._project_id,
                    query_text=codec.text(row[1]),
                    focus_mode=codec.text(row[2]),
                    response_markdown=codec.text(row[3]),
                    sources=codec.sources_from_json(codec.text(row[4])),
                    created_at_epoch_ms=codec.integer(row[5]),
                    ttl_seconds=codec.integer(row[6]),
                    score=float(score),
                )
            )
        return tuple(hits)


def _fts_error(project_id: str, error: sqlite3.Error) -> AconsoleError:
    """Translate a driver failure without echoing the query or raw message."""
    message = str(error).lower()
    malformed = (
        "fts5:" in message
        or "unterminated string" in message
        or "unknown special query" in message
        or "syntax error" in message
    )
    if malformed:
        return AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="Research cache query is malformed",
            hint="Pass a valid full-text expression",
            details={"kind": "invalid_fts_query", "project_id": project_id},
        )
    return AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message="Research cache search failed",
        retryable=True,
        hint="Retry the search; the cache was not modified",
        details={"kind": "research_cache_search_error", "project_id": project_id},
    )


ResearchCacheStore = SqliteResearchCacheStore
SqliteResearchCacheReader = SqliteResearchCacheStore
SqliteSearchCacheReader = SqliteResearchCacheStore
SearchCacheReader = SqliteResearchCacheStore

__all__ = [
    "ResearchCacheStore",
    "SearchCacheReader",
    "SqliteResearchCacheReader",
    "SqliteResearchCacheStore",
    "SqliteSearchCacheReader",
]
