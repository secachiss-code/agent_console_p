"""Transaction-scoped primitives for the K01 concept revision CAS.

The functions operate on the caller's writer connection and never begin or
commit a transaction. ``SqliteConceptRevisionUnitOfWork`` wraps them for K01.
The K05 manual provider calls the same functions inside the writer callback
that also completes the research job, so a revision and its terminal job share
one commit.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_revision_validation import (
    project_scope_violation,
    revision_conflict,
)
from infrastructure.persistence import concept_revision_codec as codec
from infrastructure.persistence import concept_revision_sql as sql


def current_head(
    connection: sqlite3.Connection,
    slug: str,
) -> tuple[str, int] | None:
    """Return ``(project_id, revision)`` for ``slug``, or ``None``."""
    return codec.select_head(connection, slug, sql.SELECT_HEAD)


def append_revision(
    connection: sqlite3.Connection,
    project_id: str,
    slug: str,
    expected_revision: int,
    body: ConceptBody,
    created_at_epoch_ms: int,
) -> ConceptRevision:
    """Insert one immutable revision and advance the head on this connection.

    The caller has already validated the slug, expectation, and body. ``0``
    creates the slug only while it does not exist; a positive value updates
    only that exact head. A slug owned by another project is refused.
    """
    head = codec.select_head(connection, slug, sql.SELECT_HEAD)
    if head is None:
        if expected_revision != 0:
            revision_conflict(slug, expected_revision, 0)
        title = body.title or slug
        cursor = connection.execute(
            sql.INSERT_DOCUMENT,
            (slug, project_id, title, body.status, 1, created_at_epoch_ms, created_at_epoch_ms),
        )
        cursor.close()
        next_revision = 1
    else:
        stored_project, current = head
        if stored_project != project_id:
            raise project_scope_violation(project_id, stored_project)
        if current != expected_revision:
            revision_conflict(slug, expected_revision, current)
        next_revision = expected_revision + 1

    revision = ConceptRevision(
        revision_id=codec.mint_revision_id(),
        project_id=project_id,
        concept_slug=slug,
        revision_num=next_revision,
        body=body,
        created_at_epoch_ms=created_at_epoch_ms,
    )
    cursor = connection.execute(sql.INSERT_REVISION, codec.revision_values(revision))
    cursor.close()

    if head is not None:
        cursor = connection.execute(
            sql.UPDATE_HEAD,
            (
                next_revision,
                body.title or slug,
                created_at_epoch_ms,
                slug,
                project_id,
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
                    project_id,
                    sql.SELECT_HEAD_FOR_PROJECT,
                ),
            )
    return revision


def load_revision(
    connection: sqlite3.Connection,
    project_id: str,
    slug: str,
    revision_num: int,
) -> ConceptRevision | None:
    """Read one committed revision of ``project_id`` from this connection."""
    cursor = connection.execute(sql.SELECT_REVISION, (slug, revision_num, project_id))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not codec.is_row(raw):
        return None
    return codec.revision_from_row(raw)


__all__ = ["append_revision", "current_head", "load_revision"]
