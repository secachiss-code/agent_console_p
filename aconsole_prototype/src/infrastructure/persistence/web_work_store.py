"""Options, tool calls and the text sent, for dialogs of a person with web models.

Writers run in the caller's transaction. An answer whose tools still have to run
has ``worked = 0`` on its question, so a crash loses none of them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

import msgspec

from application.use_cases.web_question_dto import WebQuestion
from application.use_cases.web_work_dto import Call, SavedCall, Work
from contracts.web_work_dto import WebCallView, WebOptions, WebSent
from core.tools.id_generator import IdGenerator
from infrastructure.persistence.web_sql import cell, now_ms, rows, run
from infrastructure.persistence.web_thread_store import TALK

_NAMES = msgspec.json.Decoder(tuple[str, ...])
_REACHED = "(q.granted = 1 OR q.state IN ('sent', 'answered', 'uncertain'))"


def options(connection: sqlite3.Connection, session_id: str) -> WebOptions:
    """Tools are on until a person switches them off; a dialog without a session has none."""
    if not session_id:
        return WebOptions(tools=False)
    found = rows(connection, "SELECT tools, skills_json FROM web_options WHERE session_id = ?",
                 (session_id,))
    return WebOptions(tools=found[0][0] == 1, skills=_NAMES.decode(str(found[0][1]))) \
        if found else WebOptions()


def save_options(connection: sqlite3.Connection, session_id: str, value: WebOptions) -> None:
    _ = run(connection, """INSERT INTO web_options (session_id, tools, skills_json)
        VALUES (?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET tools = excluded.tools,
        skills_json = excluded.skills_json""",
            session_id, int(value.tools), msgspec.json.encode(value.skills).decode())


def reached(connection: sqlite3.Connection, task_id: str, seq: int) -> tuple[int, str] | None:
    """Up to when the site knows the conversation, and its skills and tools."""
    found = rows(connection, f"""SELECT CASE q.base_revision WHEN 0 THEN q.created_at_epoch_ms
        ELSE q.base_revision END, q.frame FROM web_questions q
        WHERE q.task_id = ? AND q.seq < ? AND {_REACHED} ORDER BY q.seq DESC LIMIT 1""",
                 (task_id, seq))
    return (int(str(found[0][0])), str(found[0][1])) if found else None


def save_text(
    connection: sqlite3.Connection, question: WebQuestion, prompt: str, known_ms: int,
    frame: str, parts: WebSent,
) -> None:
    sent = parts.question + parts.history + parts.skills + parts.tools + parts.results
    _ = run(connection, """UPDATE web_questions SET prompt = ?, base_revision = ?, frame = ?,
        parts_json = ?, sent_tokens = ? WHERE task_id = ? AND question_id = ? AND granted = 0""",
            prompt, known_ms, frame, msgspec.json.encode(parts).decode(), sent,
            question.task_id, question.question_id)


def note_answer(
    connection: sqlite3.Connection, question: WebQuestion, tokens: int, work: bool,
) -> None:
    _ = run(connection, """UPDATE web_questions SET answer_tokens = ?, worked = ?
        WHERE task_id = ? AND question_id = ?""",
            tokens, int(not work), question.task_id, question.question_id)


def open_work(connection: sqlite3.Connection) -> tuple[Work, ...]:
    found = rows(connection, """SELECT q.task_id, q.question_id, q.answer_id, m.text
        FROM web_questions q JOIN web_messages m
        ON m.task_id = q.task_id AND m.message_id = q.answer_id
        WHERE q.worked = 0 ORDER BY q.updated_at_epoch_ms LIMIT 50""")
    return tuple(Work(*(str(value) for value in row)) for row in found)


def busy(connection: sqlite3.Connection, task_id: str) -> bool:
    return cell(connection, "SELECT 1 FROM web_questions WHERE task_id = ? AND worked = 0 LIMIT 1",
                (task_id,)) is not None


def finish(connection: sqlite3.Connection, work: Work, calls: Sequence[Call]) -> bool:
    """Save the calls of one answer; ``False`` when that has been done before."""
    if run(connection, """UPDATE web_questions SET worked = 1 WHERE task_id = ?
            AND question_id = ? AND worked = 0""", work.task_id, work.question_id) != 1:
        return False
    for place, call in enumerate(calls):
        _ = run(connection, """INSERT INTO web_calls (call_id, task_id, answer_id, place, tool,
            args_json, state, result, file_id, created_at_epoch_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                IdGenerator.web_task_id(), work.task_id, work.answer_id, place, *call, now_ms())
    return True


def unsent(connection: sqlite3.Connection, task_id: str, question_id: str,
           ) -> tuple[SavedCall, ...]:
    """Results of the conversation no site has got; those bound to ``question_id`` included.

    They belong to the conversation: after a change of the site the new one gets them."""
    found = rows(connection, f"""{TALK} SELECT c.call_id, c.tool, c.args_json, c.state, c.result,
        c.file_id FROM web_calls c LEFT JOIN web_questions q ON q.question_id = c.question_id
            AND q.task_id IN (SELECT id FROM talk)
        WHERE c.task_id IN (SELECT id FROM talk) AND (c.question_id IN ('', ?2)
            OR q.question_id IS NULL OR (q.state = 'cancelled' AND q.granted = 0))
        ORDER BY c.created_at_epoch_ms, c.place""", (task_id, question_id))
    return tuple(SavedCall(str(row[0]), Call(*(str(value) for value in row[1:])))
                 for row in found)


def bind(connection: sqlite3.Connection, calls: Sequence[SavedCall], question_id: str) -> None:
    for item in calls:
        _ = run(connection, "UPDATE web_calls SET question_id = ? WHERE call_id = ?",
                question_id, item.call_id)


def call_views(connection: sqlite3.Connection, task_id: str) -> tuple[WebCallView, ...]:
    found = rows(connection, f"""{TALK} SELECT c.call_id, c.answer_id, c.tool, c.args_json,
        c.state, CASE c.state WHEN 'failed' THEN substr(c.result, 1, 300) ELSE '' END,
        COALESCE(f.name, '') FROM web_calls c LEFT JOIN web_files f ON f.file_id = c.file_id
        WHERE c.task_id IN (SELECT id FROM talk)
        ORDER BY c.created_at_epoch_ms DESC, c.place DESC LIMIT 400""", (task_id,))
    return tuple(WebCallView(
        call_id=str(row[0]), answer_id=str(row[1]), tool=str(row[2]), args=str(row[3])[:300],
        state=str(row[4]), note=str(row[5]), file=str(row[6])) for row in reversed(found))
