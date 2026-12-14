"""Tasks for browser accounts in ``state.db``. Writers run in the caller's transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from time import time_ns

import msgspec

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_source import ConceptSource
from application.use_cases.web_report import first_line
from contracts.web_dto import WebTaskView
from infrastructure.persistence.concept_revision_ops import (
    append_revision,
    current_head,
    load_revision,
)

_TASK = msgspec.json.Decoder(WebTaskView)
_SELECT = """SELECT json_object('task_id', task_id, 'provider_id', provider_id,
    'mode_id', mode_id, 'skill_id', skill_id, 'skill_version', skill_version, 'title', t.title,
    'goal', goal, 'prompt', prompt, 'state', state, 'session_url', session_url,
    'revision', COALESCE(c.current_revision, 0), 'updated_at_ms', t.updated_at_epoch_ms)
    FROM web_tasks t LEFT JOIN concept_documents c ON c.slug = t.task_id"""


def list_tasks(connection: sqlite3.Connection) -> tuple[WebTaskView, ...]:
    return _tasks(connection, f"{_SELECT} ORDER BY t.updated_at_epoch_ms DESC, task_id LIMIT 200")


def find_task(connection: sqlite3.Connection, task_id: str) -> WebTaskView | None:
    return next(iter(_tasks(connection, f"{_SELECT} WHERE task_id = ?", (task_id,))), None)


def save_task(connection: sqlite3.Connection, task: WebTaskView) -> None:
    """A task prepared again is a draft again; its link and answers stay."""
    _run(connection, """INSERT INTO web_tasks (task_id, provider_id, mode_id, skill_id,
        skill_version, title, goal, prompt, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(task_id) DO UPDATE SET
        session_url = CASE WHEN provider_id = excluded.provider_id THEN session_url ELSE '' END,
        provider_id = excluded.provider_id, mode_id = excluded.mode_id,
        skill_id = excluded.skill_id, skill_version = excluded.skill_version,
        title = excluded.title, goal = excluded.goal, prompt = excluded.prompt, state = 'draft',
        updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
         task.task_id, task.provider_id, task.mode_id, task.skill_id, task.skill_version,
         task.title, task.goal, task.prompt, _now())


def mark_sent(connection: sqlite3.Connection, task_id: str) -> None:
    _run(connection, "UPDATE web_tasks SET state = 'sent' WHERE task_id = ? AND state = 'draft'",
         task_id)


def delete_task(connection: sqlite3.Connection, task_id: str) -> None:
    _run(connection, "DELETE FROM web_tasks WHERE task_id = ?", task_id)


def import_answer(
    connection: sqlite3.Connection, project_id: str, task: WebTaskView, text: str,
    sources: tuple[ConceptSource, ...], session_url: str,
) -> int:
    """Save the answer as a draft concept revision; the same text again adds nothing."""
    now = _now()
    head = current_head(connection, task.task_id)
    number = head[1] if head is not None else 0
    saved = load_revision(connection, project_id, task.task_id, number) if number else None
    if saved is None or saved.markdown_content != text:
        revision = append_revision(connection, project_id, task.task_id, number, ConceptBody(
            title=task.title, summary=first_line(text) or task.title, markdown_content=text,
            sources=sources, research_mode="manual", prompt_used=task.prompt,
            author_role="human", status="draft"), now)
        number = revision.revision_num
        _run(connection, "INSERT INTO web_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
             revision.revision_id, task.task_id, task.provider_id, task.mode_id, task.skill_id,
             task.skill_version, session_url, now)
    _run(connection, """UPDATE web_tasks SET state = 'imported', session_url = ?,
        updated_at_epoch_ms = ? WHERE task_id = ?""", session_url, now, task.task_id)
    return number


def _tasks(
    connection: sqlite3.Connection, query: str, values: Sequence[str] = (),
) -> tuple[WebTaskView, ...]:
    with closing(connection.execute(query, values)) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(_TASK.decode(str(row[0])) for row in rows)


def _run(connection: sqlite3.Connection, query: str, *values: str | int) -> None:
    connection.execute(query, values).close()


def _now() -> int:
    return time_ns() // 1_000_000
