"""Concepts, their options and the tool calls of a web model, in ``state.db``.

Writers run in the caller's transaction.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from time import time_ns

import msgspec

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from contracts.concept_dto import ConceptCallView, ConceptItem
from infrastructure.persistence.concept_revision_ops import (
    append_revision,
    current_head,
    load_revision,
)

_ITEM = msgspec.json.Decoder(ConceptItem)
_CALL = msgspec.json.Decoder(ConceptCallView)


def list_concepts(connection: sqlite3.Connection, project_id: str) -> tuple[ConceptItem, ...]:
    rows = _rows(connection, """SELECT json_object('slug', slug, 'title', title,
        'revision', current_revision, 'updated_at_ms', updated_at_epoch_ms)
        FROM concept_documents WHERE project_id = ?
        ORDER BY updated_at_epoch_ms DESC, slug LIMIT 200""", (project_id,))
    return tuple(_ITEM.decode(str(row[0])) for row in rows)


def read_concept(
    connection: sqlite3.Connection, project_id: str, slug: str, revision: int = 0,
) -> ConceptRevision | None:
    """``revision`` 0 is the current one."""
    head = current_head(connection, slug)
    if head is None or head[0] != project_id:
        return None
    return load_revision(connection, project_id, slug, revision or head[1])


def save_concept(
    connection: sqlite3.Connection, project_id: str, slug: str, expected: int, title: str,
    markdown: str, summary: str, author: str,
) -> int:
    """Append a revision while ``expected`` is still the current one; 0 creates the concept."""
    saved = append_revision(connection, project_id, slug, expected, ConceptBody(
        title=title, summary=summary or title, markdown_content=markdown,
        research_mode="manual", author_role=author, status="draft"), _now())
    return saved.revision_num


def delete_concept(connection: sqlite3.Connection, project_id: str, slug: str) -> None:
    _run(connection, "DELETE FROM web_tasks WHERE origin_session = ?", f"concept:{slug}")
    _run(connection, "DELETE FROM concept_documents WHERE slug = ? AND project_id = ?",
         slug, project_id)


def files_allowed(connection: sqlite3.Connection, slug: str) -> bool:
    rows = _rows(connection, "SELECT files_allowed FROM concept_options WHERE slug = ?", (slug,))
    return bool(rows and rows[0][0])


def allow_files(connection: sqlite3.Connection, slug: str, allowed: bool) -> None:
    _run(connection, """INSERT INTO concept_options (slug, files_allowed) VALUES (?, ?)
        ON CONFLICT(slug) DO UPDATE SET files_allowed = excluded.files_allowed""",
         slug, int(allowed))


def add_calls(
    connection: sqlite3.Connection, slug: str, task_id: str, message_id: str,
    calls: Sequence[tuple[str, str, str, str]],
) -> tuple[str, ...]:
    """Note ``(tool, args_json, state, result)`` once per answer; return the ids noted now."""
    added: list[str] = []
    for index, (tool, args, state, result) in enumerate(calls):
        call_id = f"{task_id}.{message_id}.{index}"
        with closing(connection.execute("""INSERT INTO concept_calls (call_id, slug, task_id,
            tool, args_json, state, result, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(call_id) DO NOTHING""",
                (call_id, slug, task_id, tool, args, state, result, _now()))) as cursor:
            if cursor.rowcount == 1:
                added.append(call_id)
    return tuple(added)


def finish_call(connection: sqlite3.Connection, call_id: str, state: str, result: str) -> None:
    _run(connection, "UPDATE concept_calls SET state = ?, result = ? WHERE call_id = ?",
         state, result, call_id)


def find_call(connection: sqlite3.Connection, call_id: str) -> ConceptCallView | None:
    return next(iter(_calls(connection, "call_id = ?", call_id)), None)


def task_calls(connection: sqlite3.Connection, task_id: str) -> tuple[ConceptCallView, ...]:
    return _calls(connection, "task_id = ?", task_id)


def mark_reported(connection: sqlite3.Connection, call_ids: Sequence[str]) -> None:
    for call_id in call_ids:
        _run(connection, "UPDATE concept_calls SET reported = 1 WHERE call_id = ?", call_id)


def project_paths(connection: sqlite3.Connection, folder: str, limit: int) -> tuple[str, ...]:
    """Indexed files below ``folder``, the whole project for an empty one."""
    prefix = folder.strip("/")
    rows = _rows(connection, """SELECT path FROM file_inventory
        WHERE ?1 = '' OR path = ?1 OR substr(path, 1, length(?1) + 1) = ?1 || '/'
        ORDER BY path LIMIT ?2""", (prefix, limit))
    return tuple(str(row[0]) for row in rows)


def _calls(
    connection: sqlite3.Connection, where: str, value: str,
) -> tuple[ConceptCallView, ...]:
    rows = _rows(connection, f"""SELECT json_object('call_id', call_id, 'task_id', task_id,
        'tool', tool, 'args', args_json, 'state', state, 'result', result,
        'reported', json(CASE reported WHEN 1 THEN 'true' ELSE 'false' END))
        FROM concept_calls WHERE {where}
        ORDER BY created_at_epoch_ms, call_id LIMIT 200""", (value,))
    return tuple(_CALL.decode(str(row[0])) for row in rows)


def _rows(
    connection: sqlite3.Connection, query: str, values: Sequence[str | int] = (),
) -> list[tuple[object, ...]]:
    with closing(connection.execute(query, values)) as cursor:
        return cursor.fetchall()


def _run(connection: sqlite3.Connection, query: str, *values: str | int) -> None:
    connection.execute(query, values).close()


def _now() -> int:
    return time_ns() // 1_000_000
