"""SQLite unit of work for the K01 concept revision CAS.

One published writer serializes the head read, immutable revision write, and
conditional head update in a single ``BEGIN IMMEDIATE`` transaction. Read
helpers use the read pool. A slug stored for another project is refused.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import final

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_revision_validation import (
    validated_body,
    validated_expected_revision,
    validated_slug,
)
from infrastructure.persistence import concept_revision_codec as codec
from infrastructure.persistence import concept_revision_ops as ops
from infrastructure.persistence import concept_revision_sql as sql
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


@final
class SqliteConceptRevisionUnitOfWork:
    """K01 writer/read adapter scoped to one open project."""

    def __init__(
        self,
        project_id: str,
        writer: SqliteWriterThread,
        reads: SqliteReadPool,
        *,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer
        self._reads: SqliteReadPool = reads
        self._clock_ms: Callable[[], int] = codec.now_ms if clock_ms is None else clock_ms

    @property
    def project_id(self) -> str:
        return self._project_id

    async def append_revision(
        self,
        slug: str,
        expected_revision: int,
        body: ConceptBody,
    ) -> ConceptRevision:
        """Write one immutable revision and move the head in one commit."""
        safe_slug = validated_slug(slug)
        expected = validated_expected_revision(expected_revision)
        prepared = validated_body(body)
        return await self._writer.submit(
            lambda connection: ops.append_revision(
                connection,
                self._project_id,
                safe_slug,
                expected,
                prepared,
                self._clock_ms(),
            ),
        )

    async def read_head(self, slug: str) -> int | None:
        """Return the committed head for this project, or ``None``."""
        safe_slug = validated_slug(slug)
        return await asyncio.to_thread(self._read_head, safe_slug)

    async def read_history(self, slug: str) -> tuple[ConceptRevision, ...]:
        """Return this project's revisions in ascending revision order."""
        safe_slug = validated_slug(slug)
        return await asyncio.to_thread(self._read_history, safe_slug)

    async def read_revision(
        self,
        slug: str,
        revision_num: int,
    ) -> ConceptRevision | None:
        """Return one committed revision of this project, or ``None``."""
        safe_slug = validated_slug(slug)
        return await asyncio.to_thread(self._read_revision, safe_slug, revision_num)

    def _read_head(self, slug: str) -> int | None:
        with self._reads.connection() as connection:
            cursor = connection.execute(sql.SELECT_HEAD_FOR_PROJECT, (slug, self._project_id))
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        if not codec.is_row(raw) or len(raw) != 1:
            return None
        return codec.integer(raw[0])

    def _read_history(self, slug: str) -> tuple[ConceptRevision, ...]:
        with self._reads.connection() as connection:
            cursor = connection.execute(sql.SELECT_HISTORY, (slug, self._project_id))
            try:
                raw: object = cursor.fetchall()
            finally:
                cursor.close()
        return tuple(codec.revision_from_row(row) for row in codec.rows(raw))

    def _read_revision(
        self,
        slug: str,
        revision_num: int,
    ) -> ConceptRevision | None:
        with self._reads.connection() as connection:
            return ops.load_revision(
                connection,
                self._project_id,
                slug,
                revision_num,
            )


# Consumers use either vocabulary; both names address the same adapter.
SqliteConceptRevisionStore = SqliteConceptRevisionUnitOfWork


__all__ = [
    "SqliteConceptRevisionStore",
    "SqliteConceptRevisionUnitOfWork",
]
