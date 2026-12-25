"""The queue of questions of web dialogs in ``state.db``. Writers run in the caller's transaction.

A check and the write it guards happen in one writer call, so two windows or a
late decision cannot both win.
"""

from __future__ import annotations

import sqlite3

import msgspec

from application.use_cases.web_delivery_rules import FINAL, advance, web_conflict
from application.use_cases.web_question_dto import NewQuestion, WebQuestion
from contracts.web_dto import WebTaskView
from contracts.web_queue_dto import WebQuestionView
from infrastructure.persistence.web_sql import cell, now_ms, rows, run

_QUESTION = msgspec.json.Decoder(WebQuestion)
_VIEW = msgspec.json.Decoder(WebQuestionView)
_COLUMNS = """json_object('task_id', q.task_id, 'question_id', q.question_id, 'seq', q.seq,
    'turn', q.turn, 'state', q.state, 'reason', q.reason, 'prompt', q.prompt,
    'attempt_id', q.attempt_id, 'granted', json(CASE q.granted WHEN 1 THEN 'true' ELSE 'false' END),
    'answer_id', q.answer_id, 'base_revision', q.base_revision, 'resolution', q.resolution,
    'approval', q.approval, 'text', COALESCE(m.text, ''))
    FROM web_questions q LEFT JOIN web_messages m
    ON m.task_id = q.task_id AND m.message_id = q.question_id AND m.role = 'question'"""
HEAD_ORDER = """CASE WHEN q.state IN ('preparing', 'needs_user', 'submitting', 'sent', 'uncertain')
    THEN 0 WHEN q.turn = 'tool_results' THEN 1 ELSE 2 END, q.seq"""
"""A question at work keeps the head; results of tools go before the next question of a person."""


def create(connection: sqlite3.Connection, task: WebTaskView, new: NewQuestion) -> str:
    """Add ``new`` at the end of its dialog; a repeated request returns the question it made."""
    if new.request_id:
        found = rows(connection, """SELECT question_id, request_digest FROM web_questions
            WHERE request_owner = ? AND request_id = ?""", (new.request_owner, new.request_id))
        if found:
            if str(found[0][1]) != new.request_digest:
                raise web_conflict("Этот запрос уже был отправлен с другим текстом.",
                                   "request_conflict", question_id=str(found[0][0]))
            return str(found[0][0])
    now = now_ms()
    _ = run(connection, """INSERT INTO web_tasks (task_id, provider_id, mode_id, skill_id,
        skill_version, title, goal, prompt, updated_at_epoch_ms, origin_session, run_owner,
        continues, session_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?) ON CONFLICT(task_id) DO NOTHING""",
            task.task_id, task.provider_id, task.mode_id, task.skill_id, task.skill_version,
            task.title, new.text, now, task.origin_session, task.run_owner, task.continues,
            task.session_id)
    if task.run_owner:
        # An approval lasts as long as the run of the agent that asked last.
        _ = run(connection, "UPDATE web_tasks SET run_owner = ? WHERE task_id = ?",
                task.run_owner, task.task_id)
    if cell(connection, "SELECT closed FROM web_tasks WHERE task_id = ?", (task.task_id,)) == 1:
        raise web_conflict("Эта беседа закрыта: начните новую.", "dialog_closed")
    seq = int(str(cell(connection, "SELECT COALESCE(MAX(seq), 0) + 1 FROM web_questions "
                       + "WHERE task_id = ?", (task.task_id,))))
    _ = run(connection, """INSERT INTO web_messages (task_id, message_id, role, text,
        sources_json, created_at_epoch_ms, question_id) VALUES (?, ?, 'question', ?, '[]', ?, ?)""",
            task.task_id, new.question_id, new.text, now, new.question_id)
    _ = run(connection, """INSERT INTO web_questions (task_id, question_id, seq, turn, state,
        reason, prompt, base_revision, approval, request_owner, request_id, request_digest,
        created_at_epoch_ms, updated_at_epoch_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            task.task_id, new.question_id, seq, new.turn, new.state, new.reason, new.prompt,
            new.base_revision, new.approval, new.request_owner, new.request_id,
            new.request_digest, now, now)
    touch(connection, task.task_id, now)
    return new.question_id


def find(connection: sqlite3.Connection, task_id: str, question_id: str) -> WebQuestion | None:
    found = rows(connection, f"SELECT {_COLUMNS} WHERE q.task_id = ? AND q.question_id = ?",
                 (task_id, question_id))
    return _QUESTION.decode(str(found[0][0])) if found else None


def task_of(connection: sqlite3.Connection, question_id: str) -> str | None:
    """The dialog of a question created by AConsole; such ids are unique."""
    found = cell(connection, "SELECT task_id FROM web_questions WHERE question_id = ? LIMIT 1",
                 (question_id,))
    return None if found is None else str(found)


def head(connection: sqlite3.Connection, task_id: str) -> WebQuestion | None:
    """The question that may go next, or is at work, in one dialog."""
    found = rows(connection, f"""SELECT {_COLUMNS} WHERE q.task_id = ?
        AND q.state NOT IN ('answered', 'cancelled') ORDER BY {HEAD_ORDER} LIMIT 1""", (task_id,))
    return _QUESTION.decode(str(found[0][0])) if found else None


def last(connection: sqlite3.Connection, task_id: str) -> WebQuestion | None:
    found = rows(connection, f"SELECT {_COLUMNS} WHERE q.task_id = ? ORDER BY q.seq DESC LIMIT 1",
                 (task_id,))
    return _QUESTION.decode(str(found[0][0])) if found else None


def in_states(connection: sqlite3.Connection, states: tuple[str, ...]) -> tuple[WebQuestion, ...]:
    marks = ", ".join("?" for _ in states)
    found = rows(connection, f"SELECT {_COLUMNS} WHERE q.state IN ({marks}) ORDER BY q.task_id, "
                 + "q.seq", states)
    return tuple(_QUESTION.decode(str(row[0])) for row in found)


def views(connection: sqlite3.Connection, task_id: str) -> tuple[WebQuestionView, ...]:
    """The questions of a dialog to show; of a very long one only its end."""
    found = rows(connection, """SELECT json_object('question_id', q.question_id, 'seq', q.seq,
        'turn', q.turn, 'state', q.state, 'reason', q.reason,
        'granted', json(CASE q.granted WHEN 1 THEN 'true' ELSE 'false' END),
        'answer_id', q.answer_id, 'title', substr(COALESCE(m.text, ''), 1, 120),
        'sent', json(CASE q.parts_json WHEN '' THEN 'null' ELSE q.parts_json END),
        'answer_tokens', q.answer_tokens)
        FROM web_questions q LEFT JOIN web_messages m ON m.task_id = q.task_id
        AND m.message_id = q.question_id AND m.role = 'question'
        WHERE q.task_id = ? ORDER BY q.seq DESC LIMIT 200""", (task_id,))
    return tuple(_VIEW.decode(str(row[0])) for row in reversed(found))


def move(
    connection: sqlite3.Connection, question: WebQuestion, event: str, reason: str = "",
    resolution: str = "", approval: str | None = None,
) -> str | None:
    """Apply ``event`` while the question is still as read; the new state or ``None``.

    ``resolution`` names the decision of a person that made this move; any other
    move forgets the previous one, so only an immediate repeat returns its outcome."""
    target = advance(question.state, event, question.granted)
    if target is None:
        return None
    changed = run(connection, """UPDATE web_questions SET state = ?, reason = ?,
        resolution = ?, approval = ?,
        updated_at_epoch_ms = ?
        WHERE task_id = ? AND question_id = ? AND state = ? AND granted = ?""",
                  target, reason, resolution,
                  question.approval if approval is None else approval, now_ms(),
                  question.task_id, question.question_id, question.state, int(question.granted))
    if changed != 1:
        return None
    if target == "sent":
        count_turn(connection, question)
    if target in FINAL:
        touch(connection, question.task_id, now_ms())
    return target


def last_seen(connection: sqlite3.Connection, task_id: str, seq: int) -> int | None:
    """The revision given with the latest earlier question that may have reached the site."""
    found = rows(connection, """SELECT base_revision FROM web_questions WHERE task_id = ?
        AND seq < ? AND (granted = 1 OR state IN ('sent', 'answered', 'uncertain'))
        ORDER BY seq DESC LIMIT 1""", (task_id, seq))
    return int(str(found[0][0])) if found else None


def open_turn(connection: sqlite3.Connection, task_id: str, turn: str) -> bool:
    return cell(connection, """SELECT 1 FROM web_questions WHERE task_id = ? AND turn = ?
        AND state NOT IN ('answered', 'cancelled') LIMIT 1""", (task_id, turn)) is not None


def set_base(connection: sqlite3.Connection, question: WebQuestion, revision: int) -> None:
    _ = run(connection, """UPDATE web_questions SET base_revision = ? WHERE task_id = ?
        AND question_id = ? AND granted = 0""", revision, question.task_id, question.question_id)


def count_turn(connection: sqlite3.Connection, question: WebQuestion) -> None:
    """A question reached the site: results of tools in a row count, a person's resets."""
    _ = run(connection, """UPDATE web_tasks SET auto_steps = CASE WHEN ? = 'tool_results'
        THEN auto_steps + 1 ELSE 0 END WHERE task_id = ?""", question.turn, question.task_id)


def set_prompt(connection: sqlite3.Connection, question: WebQuestion, prompt: str) -> None:
    _ = run(connection, """UPDATE web_questions SET prompt = ? WHERE task_id = ?
        AND question_id = ? AND granted = 0""", prompt, question.task_id, question.question_id)


def touch(connection: sqlite3.Connection, task_id: str, now: int) -> None:
    _ = run(connection, "UPDATE web_tasks SET updated_at_epoch_ms = ? WHERE task_id = ?",
            now, task_id)
