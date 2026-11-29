"""SQLite reader for the K02 exact research cache.

The reader is bound to one project's published read pool. The exact request
hash already contains the project scope, so the lookup is a single primary-key
read of ``search_cache``. The returned ``CacheHit`` carries the same project
id; the use case compares it with the caller's project before returning the
row. FTS lookup remains K11.
"""

from __future__ import annotations

from typing import final

from application.use_cases.read_research_cache import CacheHit
from infrastructure.persistence import concept_revision_codec as codec
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

_SELECT_EXACT = """
SELECT request_hash, query_text, focus_mode, response_markdown, sources_json,
       created_at_epoch_ms, ttl_seconds
FROM search_cache
WHERE request_hash = ?
LIMIT 1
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
