"""Answers of web dialogs bound to their questions. Writers run in the caller's transaction.

The id of an answer on the site is its receipt: the same id and text again
return the saved message, after the dialog moved on too. Another text under
the same id, or a second answer to one question, needs a person.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import NamedTuple

import msgspec

from application.use_cases.web_delivery_rules import web_conflict
from application.use_cases.web_question_dto import WebQuestion
from contracts.web_dto import WebSource
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence.web_sql import now_ms, rows, run

_BY_HAND = ("queued", "needs_user", "submitting", "sent", "uncertain")
_BY_ATTEMPT = ("needs_user", "submitting", "sent", "uncertain")
type Saved = Callable[[sqlite3.Connection, WebQuestion, str], None]
"""Runs in the same transaction after an answer became the answer of its question."""


class Answer(NamedTuple):
    task_id: str
    question_id: str
    attempt_id: str
    reply_id: str
    text: str
    sources: tuple[WebSource, ...]
    session_url: str
    history_only: bool


def import_answer(connection: sqlite3.Connection, answer: Answer, saved: Saved | None) -> str:
    """Save ``answer`` and return the id of its message."""
    if answer.reply_id:
        found = rows(connection, """SELECT role, text, question_id FROM web_messages
            WHERE task_id = ? AND message_id = ?""", (answer.task_id, answer.reply_id))
        if found:
            role, text, bound = (str(value) for value in found[0])
            if role == "answer" and text == answer.text:
                return answer.reply_id
            raise web_conflict("Под этим номером уже сохранён другой ответ: сверьте его вручную.",
                               "reply_conflict", question_id=bound)
    question = _question(connection, answer)
    if question.state == "answered" and not answer.history_only and rows(connection, """SELECT 1
            FROM web_messages WHERE task_id = ? AND message_id = ? AND text = ?""",
            (answer.task_id, question.answer_id, answer.text)):
        return question.answer_id
    if question.state == "answered" or answer.history_only:
        if not answer.history_only or answer.attempt_id:
            raise web_conflict("У этого вопроса уже есть ответ: сверьте его вручную.",
                               "answer_conflict", question_id=question.question_id)
        return _insert(connection, answer, question.question_id)
    allowed = _BY_ATTEMPT if answer.attempt_id else _BY_HAND
    if question.state not in allowed or (
            answer.attempt_id and answer.attempt_id != question.attempt_id):
        raise web_conflict("Ответ не подходит к состоянию вопроса: сохраните его вручную.",
                           "stale_attempt", question_id=question.question_id,
                           state=question.state)
    message = _insert(connection, answer, question.question_id)
    changed = run(connection, """UPDATE web_questions SET state = 'answered', answer_id = ?,
        reason = '', resolution = '', updated_at_epoch_ms = ?
        WHERE task_id = ? AND question_id = ? AND state = ?""",
                  message, now_ms(), question.task_id, question.question_id, question.state)
    if changed != 1:
        raise web_conflict("Вопрос изменился, пока сохранялся ответ.", "transition_invalid")
    if question.state != "sent":
        questions.count_turn(connection, question)
    if answer.session_url:
        _ = run(connection, "UPDATE web_tasks SET session_url = ? WHERE task_id = ?",
                answer.session_url, answer.task_id)
    questions.touch(connection, answer.task_id, now_ms())
    if saved is not None:
        saved(connection, question, message)
    return message


def _question(connection: sqlite3.Connection, answer: Answer) -> WebQuestion:
    if answer.question_id:
        question = questions.find(connection, answer.task_id, answer.question_id)
    else:
        question = questions.head(connection, answer.task_id) or questions.last(
            connection, answer.task_id)
    if question is None:
        raise web_conflict("В этой беседе нет такого вопроса.", "question_unknown")
    return question


def _insert(connection: sqlite3.Connection, answer: Answer, question_id: str) -> str:
    message = answer.reply_id or IdGenerator.web_task_id()
    _ = run(connection, """INSERT INTO web_messages (task_id, message_id, role, text,
        sources_json, created_at_epoch_ms, question_id, attempt_id)
        VALUES (?, ?, 'answer', ?, ?, ?, ?, ?)""",
            answer.task_id, message, answer.text, msgspec.json.encode(answer.sources).decode(),
            now_ms(), question_id, answer.attempt_id)
    return message
