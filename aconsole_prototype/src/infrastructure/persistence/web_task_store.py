"""Dialogs with browser accounts in ``state.db``. Writers run in the caller's transaction.

The questions of a dialog and their states live in ``web_question_store``."""

from __future__ import annotations

import sqlite3

import msgspec

from application.use_cases.concept_body import ConceptBody
from application.use_cases.web_report import first_line, sources
from contracts.web_dto import WebMessageView, WebSource, WebTaskView
from infrastructure.persistence.concept_revision_ops import (
    append_revision,
    current_head,
    load_revision,
)
from infrastructure.persistence.web_question_store import HEAD_ORDER
from infrastructure.persistence.web_sql import now_ms, rows, run

_TASK = msgspec.json.Decoder(WebTaskView)
_MESSAGE = msgspec.json.Decoder(WebMessageView)
_SOURCES = msgspec.json.Decoder(tuple[WebSource, ...])
_SELECT = f"""SELECT json_object('task_id', t.task_id, 'provider_id', t.provider_id,
    'mode_id', t.mode_id, 'skill_id', t.skill_id, 'skill_version', t.skill_version,
    'title', t.title, 'prompt', COALESCE(h.prompt, ''), 'session_url', t.session_url,
    'state', CASE WHEN h.state IS NULL THEN 'imported'
        WHEN h.state IN ('submitting', 'sent', 'uncertain') THEN 'sent' ELSE 'draft' END,
    'updated_at_ms', t.updated_at_epoch_ms, 'origin_session', t.origin_session, 'hold', t.hold,
    'closed', json(CASE t.closed WHEN 1 THEN 'true' ELSE 'false' END), 'run_owner', t.run_owner,
    'head_question', COALESCE(h.question_id, ''), 'head_state', COALESCE(h.state, ''),
    'head_reason', COALESCE(h.reason, ''), 'auto_steps', t.auto_steps,
    'continues', t.continues, 'session_id', t.session_id,
    'asked_at_ms', (SELECT COALESCE(MAX(a.created_at_epoch_ms), 0) FROM web_questions a
        WHERE a.task_id = t.task_id AND a.turn <> 'tool_results'),
    'waiting', (SELECT COUNT(*) FROM web_questions w WHERE w.task_id = t.task_id
        AND w.state NOT IN ('answered', 'cancelled')) - (h.question_id IS NOT NULL))
    FROM web_tasks t LEFT JOIN web_questions h ON h.task_id = t.task_id
    AND h.question_id = (SELECT q.question_id FROM web_questions q WHERE q.task_id = t.task_id
        AND q.state NOT IN ('answered', 'cancelled') ORDER BY {HEAD_ORDER} LIMIT 1)"""


def list_tasks(connection: sqlite3.Connection) -> tuple[WebTaskView, ...]:
    return _tasks(connection, f"{_SELECT} ORDER BY t.updated_at_epoch_ms DESC, t.task_id "
                  + "LIMIT 1000")


def find_task(connection: sqlite3.Connection, task_id: str) -> WebTaskView | None:
    return next(iter(_tasks(connection, f"{_SELECT} WHERE t.task_id = ?", (task_id,))), None)


def list_messages(connection: sqlite3.Connection, task_id: str) -> tuple[WebMessageView, ...]:
    """The conversation, oldest first; of a very long one only its end."""
    found = rows(connection, """SELECT json_object('message_id', message_id, 'role', role,
        'text', text, 'created_at_ms', created_at_epoch_ms, 'question_id', question_id)
        FROM web_messages WHERE task_id = ? ORDER BY rowid DESC LIMIT 200""", (task_id,))
    return tuple(_MESSAGE.decode(str(row[0])) for row in reversed(found))


def message_text(connection: sqlite3.Connection, task_id: str, message_id: str) -> str:
    found = rows(connection, "SELECT text FROM web_messages WHERE task_id = ? AND message_id = ?",
                 (task_id, message_id))
    return str(found[0][0]) if found else ""


def session_tasks(connection: sqlite3.Connection, session_id: str) -> tuple[WebTaskView, ...]:
    return _tasks(connection, f"""{_SELECT} WHERE t.origin_session = ?
        ORDER BY t.updated_at_epoch_ms DESC LIMIT 100""", (session_id,))


def site_tasks(connection: sqlite3.Connection, provider_id: str) -> tuple[str, ...]:
    found = rows(connection, "SELECT task_id FROM web_tasks WHERE provider_id = ?", (provider_id,))
    return tuple(str(row[0]) for row in found)


def delete_task(connection: sqlite3.Connection, task_id: str) -> None:
    """Forget a local dialog; its concepts and the conversation on the site stay."""
    _ = run(connection, "DELETE FROM web_tasks WHERE task_id = ?", task_id)


def keep_answer(
    connection: sqlite3.Connection, project_id: str, task: WebTaskView, title: str,
    message_id: str,
) -> bool:
    """Save an answer as a draft concept of its conversation; the same text again adds nothing."""
    row = next(iter(rows(connection, """SELECT m.text, m.sources_json, COALESCE(q.prompt, '')
        FROM web_messages m LEFT JOIN web_questions q
        ON q.task_id = m.task_id AND q.question_id = m.question_id
        WHERE m.task_id = ? AND m.message_id = ? AND m.role = 'answer'""",
        (task.task_id, message_id))), None)
    if row is None:
        return False
    text, now = str(row[0]), now_ms()
    head = current_head(connection, task.task_id)
    number = head[1] if head is not None else 0
    saved = load_revision(connection, project_id, task.task_id, number) if number else None
    if saved is None or saved.markdown_content != text:
        revision = append_revision(connection, project_id, task.task_id, number, ConceptBody(
            title=title, summary=first_line(text) or title, markdown_content=text,
            sources=sources(text, _SOURCES.decode(str(row[1]))), research_mode="manual",
            prompt_used=str(row[2]), author_role="human", status="draft"), now)
        _ = run(connection, "INSERT INTO web_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                revision.revision_id, task.task_id, task.provider_id, task.mode_id, task.skill_id,
                task.skill_version, task.session_url, now)
    return True


def _tasks(
    connection: sqlite3.Connection, query: str, values: tuple[str, ...] = (),
) -> tuple[WebTaskView, ...]:
    return tuple(_TASK.decode(str(row[0])) for row in rows(connection, query, values))
