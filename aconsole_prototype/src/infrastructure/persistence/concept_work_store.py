"""Concepts and their options in ``state.db``. Writers run in the caller's transaction.

The tool calls of a web model live in ``concept_call_store``, the answers still
to work on in ``concept_job_store``.
"""

from __future__ import annotations

import sqlite3

import msgspec

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from contracts.concept_dto import ConceptItem
from infrastructure.persistence.concept_revision_ops import (
    append_revision,
    current_head,
    load_revision,
)
from infrastructure.persistence.web_sql import cell, now_ms, rows, run

_ITEM = msgspec.json.Decoder(ConceptItem)


def list_concepts(connection: sqlite3.Connection, project_id: str) -> tuple[ConceptItem, ...]:
    """For the list only; the chosen concept is read by its key."""
    found = rows(connection, """SELECT json_object('slug', slug, 'title', title,
        'revision', current_revision, 'updated_at_ms', updated_at_epoch_ms)
        FROM concept_documents WHERE project_id = ?
        ORDER BY updated_at_epoch_ms DESC, slug LIMIT 200""", (project_id,))
    return tuple(_ITEM.decode(str(row[0])) for row in found)


def head(connection: sqlite3.Connection, project_id: str, slug: str) -> int:
    """The current revision of ``slug`` in this project, 0 when there is none."""
    found = current_head(connection, slug)
    return found[1] if found is not None and found[0] == project_id else 0


def project_of(connection: sqlite3.Connection, slug: str) -> str:
    found = current_head(connection, slug)
    return found[0] if found is not None else ""


def read_concept(
    connection: sqlite3.Connection, project_id: str, slug: str, revision: int = 0,
) -> ConceptRevision | None:
    """``revision`` 0 is the current one."""
    number = head(connection, project_id, slug)
    return load_revision(connection, project_id, slug, revision or number) if number else None


def revision_title(connection: sqlite3.Connection, slug: str, revision: int) -> str | None:
    """The title kept with a revision; ``None`` for one older than titles in revisions."""
    found = cell(connection, """SELECT title FROM concept_revisions
        WHERE concept_slug = ? AND revision_num = ?""", (slug, revision))
    return None if found is None else str(found)


def save_concept(
    connection: sqlite3.Connection, project_id: str, slug: str, expected: int, title: str,
    markdown: str, summary: str, author: str,
) -> int:
    """Append a revision while ``expected`` is still the current one; 0 creates the concept.

    The sources of the base revision stay with the new one."""
    base = load_revision(connection, project_id, slug, expected) if expected else None
    saved = append_revision(connection, project_id, slug, expected, ConceptBody(
        title=title, summary=summary or title, markdown_content=markdown,
        sources=base.body.sources if base is not None else (), research_mode="manual",
        author_role=author, status="draft"), now_ms())
    return saved.revision_num


def restore(
    connection: sqlite3.Connection, project_id: str, slug: str, revision: int, expected: int,
) -> int:
    """A new revision from an earlier one, while ``expected`` is still the current one."""
    old = load_revision(connection, project_id, slug, revision)
    if old is None:
        raise ValueError("Такой ревизии нет.")
    title = revision_title(connection, slug, revision) or old.body.title
    saved = append_revision(connection, project_id, slug, expected, ConceptBody(
        title=title, summary=f"Восстановлена ревизия {revision}",
        markdown_content=old.body.markdown_content, sources=old.body.sources,
        research_mode="manual", author_role="human", status="draft"), now_ms())
    return saved.revision_num


def delete_concept(connection: sqlite3.Connection, project_id: str, slug: str) -> None:
    _ = run(connection, "DELETE FROM web_tasks WHERE origin_session = ?", f"concept:{slug}")
    _ = run(connection, "DELETE FROM concept_documents WHERE slug = ? AND project_id = ?",
            slug, project_id)


def files_allowed(connection: sqlite3.Connection, slug: str) -> bool:
    return cell(connection, "SELECT files_allowed FROM concept_options WHERE slug = ?",
                (slug,)) == 1


def allow_files(connection: sqlite3.Connection, slug: str, allowed: bool) -> None:
    _ = run(connection, """INSERT INTO concept_options (slug, files_allowed) VALUES (?, ?)
        ON CONFLICT(slug) DO UPDATE SET files_allowed = excluded.files_allowed""",
            slug, int(allowed))


def project_paths(connection: sqlite3.Connection, folder: str, limit: int) -> tuple[str, ...]:
    """Indexed files below ``folder``, the whole project for an empty one."""
    prefix = folder.strip("/")
    found = rows(connection, """SELECT path FROM file_inventory
        WHERE ?1 = '' OR path = ?1 OR substr(path, 1, length(?1) + 1) = ?1 || '/'
        ORDER BY path LIMIT ?2""", (prefix, limit))
    return tuple(str(row[0]) for row in found)
