"""Tasks for browser accounts in ``state.db``. Writers run in the caller's transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from time import time_ns

import msgspec

from application.use_cases.concept_body import ConceptBody
from application.use_cases.web_report import first_line, sources
from contracts.web_dto import WebMessageView, WebSource, WebTaskView
from core.tools.id_generator import IdGenerator
from infrastructure.persistence.concept_revision_ops import (
    append_revision,
    current_head,
    load_revision,
)

_TASK = msgspec.json.Decoder(WebTaskView)
_MESSAGE = msgspec.json.Decoder(WebMessageView)
_SOURCES = msgspec.json.Decoder(tuple[WebSource, ...])
_SELECT = """SELECT json_object('task_id', task_id, 'provider_id', provider_id,
    'mode_id', mode_id, 'skill_id', skill_id, 'skill_version', skill_version, 'title', title,
    'prompt', prompt, 'state', state, 'session_url', session_url,
    'updated_at_ms', updated_at_epoch_ms, 'origin_session', origin_session, 'hold', hold)
    FROM web_tasks"""


def list_tasks(connection: sqlite3.Connection) -> tuple[WebTaskView, ...]:
    return _tasks(connection, f"{_SELECT} ORDER BY updated_at_epoch_ms DESC, task_id LIMIT 200")


def find_task(connection: sqlite3.Connection, task_id: str) -> WebTaskView | None:
    return next(iter(_tasks(connection, f"{_SELECT} WHERE task_id = ?", (task_id,))), None)


def list_messages(connection: sqlite3.Connection, task_id: str) -> tuple[WebMessageView, ...]:
    """The conversation, oldest first; of a very long one only its end."""
    rows = _rows(connection, """SELECT json_object('message_id', message_id, 'role', role,
        'text', text, 'created_at_ms', created_at_epoch_ms) FROM web_messages
        WHERE task_id = ? ORDER BY rowid DESC LIMIT 200""", (task_id,))
    return tuple(_MESSAGE.decode(str(row[0])) for row in reversed(rows))


def ask(connection: sqlite3.Connection, task: WebTaskView, question: str) -> None:
    """Add ``question``; a question that never reached the site gives way to it."""
    now = _now()
    _run(connection, """INSERT INTO web_tasks (task_id, provider_id, mode_id, skill_id,
        skill_version, title, goal, prompt, updated_at_epoch_ms, origin_session)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(task_id) DO NOTHING""",
         task.task_id, task.provider_id, task.mode_id, task.skill_id, task.skill_version,
         task.title, question, task.prompt, now, task.origin_session)
    _run(connection, """DELETE FROM web_messages WHERE rowid = (SELECT MAX(rowid)
        FROM web_messages WHERE task_id = ?1) AND role = 'question'
        AND (SELECT state FROM web_tasks WHERE task_id = ?1) = 'draft'""", task.task_id)
    _run(connection, "INSERT INTO web_messages VALUES (?, ?, 'question', ?, '[]', ?)",
         task.task_id, IdGenerator.web_task_id(), question, now)
    _run(connection, """UPDATE web_tasks SET state = 'draft', prompt = ?, updated_at_epoch_ms = ?,
        hold = ? WHERE task_id = ?""", task.prompt, now, task.hold, task.task_id)


def hold(connection: sqlite3.Connection, task_id: str, reason: str) -> None:
    """``reason`` is empty to let an agent's question go to the site."""
    _run(connection, "UPDATE web_tasks SET hold = ? WHERE task_id = ?", reason, task_id)


def pending(connection: sqlite3.Connection) -> tuple[WebTaskView, ...]:
    """Questions of agents that may go to the site and have not gone yet."""
    return _tasks(connection, f"""{_SELECT} WHERE origin_session != '' AND hold = ''
        AND state = 'draft' ORDER BY updated_at_epoch_ms LIMIT 20""")


def session_tasks(connection: sqlite3.Connection, session_id: str) -> tuple[WebTaskView, ...]:
    return _tasks(connection, f"""{_SELECT} WHERE origin_session = ?
        ORDER BY updated_at_epoch_ms DESC LIMIT 100""", (session_id,))


def mark_sent(connection: sqlite3.Connection, task_id: str) -> None:
    _run(connection, "UPDATE web_tasks SET state = 'sent' WHERE task_id = ? AND state = 'draft'",
         task_id)


def delete_task(connection: sqlite3.Connection, task_id: str) -> None:
    _run(connection, "DELETE FROM web_tasks WHERE task_id = ?", task_id)


def import_answer(
    connection: sqlite3.Connection, task: WebTaskView, reply_id: str, text: str,
    links: tuple[WebSource, ...], session_url: str,
) -> None:
    now = _now()
    _run(connection, """INSERT INTO web_messages VALUES (?, ?, 'answer', ?, ?, ?)
        ON CONFLICT(task_id, message_id) DO UPDATE SET
        text = excluded.text, sources_json = excluded.sources_json WHERE role = 'answer'""",
         task.task_id, reply_id or IdGenerator.web_task_id(), text,
         msgspec.json.encode(links).decode(), now)
    _run(connection, """UPDATE web_tasks SET state = 'imported',
        session_url = CASE WHEN ?1 = '' THEN session_url ELSE ?1 END, updated_at_epoch_ms = ?2
        WHERE task_id = ?3""", session_url, now, task.task_id)


def keep_answer(
    connection: sqlite3.Connection, project_id: str, task: WebTaskView, title: str,
    message_id: str,
) -> bool:
    """Save an answer as a draft concept of its conversation; the same text again adds nothing."""
    row = next(iter(_rows(connection, """SELECT text, sources_json FROM web_messages
        WHERE task_id = ? AND message_id = ? AND role = 'answer'""", (task.task_id, message_id))),
        None)
    if row is None:
        return False
    text, now = str(row[0]), _now()
    head = current_head(connection, task.task_id)
    number = head[1] if head is not None else 0
    saved = load_revision(connection, project_id, task.task_id, number) if number else None
    if saved is None or saved.markdown_content != text:
        revision = append_revision(connection, project_id, task.task_id, number, ConceptBody(
            title=title, summary=first_line(text) or title, markdown_content=text,
            sources=sources(text, _SOURCES.decode(str(row[1]))), research_mode="manual",
            prompt_used=task.prompt, author_role="human", status="draft"), now)
        _run(connection, "INSERT INTO web_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
             revision.revision_id, task.task_id, task.provider_id, task.mode_id, task.skill_id,
             task.skill_version, task.session_url, now)
    return True


def _tasks(
    connection: sqlite3.Connection, query: str, values: Sequence[str] = (),
) -> tuple[WebTaskView, ...]:
    return tuple(_TASK.decode(str(row[0])) for row in _rows(connection, query, values))


def _rows(
    connection: sqlite3.Connection, query: str, values: Sequence[str] = (),
) -> list[tuple[object, ...]]:
    with closing(connection.execute(query, values)) as cursor:
        return cursor.fetchall()


def _run(connection: sqlite3.Connection, query: str, *values: str | int) -> None:
    connection.execute(query, values).close()


def _now() -> int:
    return time_ns() // 1_000_000
