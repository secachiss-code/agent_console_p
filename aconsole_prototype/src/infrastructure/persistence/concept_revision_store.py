"""SQLite unit of work for the K01 concept revision CAS.

One published writer serializes the head read, immutable revision write, and
conditional head update in a single ``BEGIN IMMEDIATE`` transaction. Read
helpers use the read pool. A slug stored for another project is refused.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from typing import final

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_revision_validation import (
    project_scope_violation,
    revision_conflict,
    validated_body,
    validated_expected_revision,
    validated_slug,
)
from infrastructure.persistence import concept_revision_codec as codec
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
            lambda connection: self._append(connection, safe_slug, expected, prepared),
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

    def _append(
        self,
        connection: sqlite3.Connection,
        slug: str,
        expected_revision: int,
        body: ConceptBody,
    ) -> ConceptRevision:
        current_time = self._clock_ms()
        head = codec.select_head(connection, slug, sql.SELECT_HEAD)
        if head is None:
            if expected_revision != 0:
                revision_conflict(slug, expected_revision, 0)
            title = body.title or slug
            cursor = connection.execute(
                sql.INSERT_DOCUMENT,
                (slug, self._project_id, title, body.status, 1, current_time, current_time),
            )
            cursor.close()
            next_revision = 1
        else:
            stored_project, current = head
            if stored_project != self._project_id:
                raise project_scope_violation(self._project_id, stored_project)
            if current != expected_revision:
                revision_conflict(slug, expected_revision, current)
            next_revision = expected_revision + 1

        revision = ConceptRevision(
            revision_id=codec.mint_revision_id(),
            project_id=self._project_id,
            concept_slug=slug,
            revision_num=next_revision,
            body=body,
            created_at_epoch_ms=current_time,
        )
        cursor = connection.execute(sql.INSERT_REVISION, codec.revision_values(revision))
        cursor.close()

        if head is not None:
            cursor = connection.execute(
                sql.UPDATE_HEAD,
                (
                    next_revision,
                    body.title or slug,
                    current_time,
                    slug,
                    self._project_id,
                    expected_revision,
                ),
            )
            try:
                changed = cursor.rowcount
            finally:
                cursor.close()
            if changed != 1:
                revision_conflict(
                    slug,
                    expected_revision,
                    codec.read_current_head(
                        connection,
                        slug,
                        self._project_id,
                        sql.SELECT_HEAD_FOR_PROJECT,
                    ),
                )
        return revision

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
            cursor = connection.execute(
                sql.SELECT_REVISION,
                (slug, revision_num, self._project_id),
            )
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        if not codec.is_row(raw):
            return None
        return codec.revision_from_row(raw)


# Consumers use either vocabulary; both names address the same adapter.
SqliteConceptRevisionStore = SqliteConceptRevisionUnitOfWork


__all__ = [
    "SqliteConceptRevisionStore",
    "SqliteConceptRevisionUnitOfWork",
]
