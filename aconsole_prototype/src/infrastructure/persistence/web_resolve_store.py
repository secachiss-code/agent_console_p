"""Decisions of a person and of approvals about one question. Writers run in the caller's
transaction."""

from __future__ import annotations

import sqlite3

from application.use_cases.web_delivery_rules import FINAL, RESOLVE_ACTIONS, web_conflict
from application.use_cases.web_question_dto import WebQuestion
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence.web_sql import now_ms, run

_REASONS = {"confirm_not_sent": "not_sent", "finish_without_answer": "finished",
            "cancel": "cancelled", "close_dialog": "closed", "approve_recovery": "",
            "resume_preparation": "", "confirm_sent": "confirmed", "send_manually": "manual"}


def resolve(connection: sqlite3.Connection, task_id: str, question_id: str, action: str) -> str:
    """Apply ``action``; a repeat of the decision applied last returns its outcome."""
    if action not in RESOLVE_ACTIONS:
        raise web_conflict("Нет такого действия.", "unknown_action")
    question = questions.find(connection, task_id, question_id)
    if question is None:
        raise web_conflict("Этого вопроса уже нет.", "deleted")
    if question.resolution == action:
        return question.state
    if action == "close_dialog":
        return close_dialog(connection, task_id, question)
    moved = questions.move(connection, question, action, _REASONS[action], action,
                           "person" if action == "approve_recovery" else None)
    if moved is None:
        raise web_conflict(f"Сейчас это действие недоступно: вопрос в состоянии {question.state}.",
                           "transition_invalid", state=question.state)
    return moved


def close_dialog(connection: sqlite3.Connection, task_id: str, chosen: WebQuestion) -> str:
    """No more questions go to this conversation; those that wait stay visible as cancelled."""
    _ = run(connection, "UPDATE web_tasks SET closed = 1, updated_at_epoch_ms = ? "
                      + "WHERE task_id = ?", now_ms(), task_id)
    for question in questions.in_states(connection, ("approval", "queued", "preparing",
                                                     "needs_user", "submitting", "sent",
                                                     "uncertain")):
        if question.task_id == task_id:
            _ = questions.move(connection, question, "close_dialog", "closed",
                               "close_dialog" if question.question_id == chosen.question_id
                               else "")
    if chosen.state in FINAL:
        _ = run(connection, """UPDATE web_questions SET resolution = 'close_dialog'
            WHERE task_id = ? AND question_id = ?""", task_id, chosen.question_id)
    return "cancelled" if chosen.state not in FINAL else chosen.state


def approve(connection: sqlite3.Connection, task_id: str, question_id: str, allowed: bool,
            reason: str = "") -> str | None:
    """The approval card of exactly this question decided, while it still waits for it."""
    question = questions.find(connection, task_id, question_id)
    if question is None or question.state != "approval":
        return None
    return questions.move(connection, question, "approve" if allowed else "refuse",
                          reason or ("" if allowed else "refused"),
                          approval="run" if allowed else "")


def to_approval(connection: sqlite3.Connection, question: WebQuestion, reason: str) -> bool:
    """A question of an agent that is no longer allowed waits for a decision again."""
    return run(connection, """UPDATE web_questions SET state = 'approval', reason = ?,
        approval = '', resolution = '' WHERE task_id = ? AND question_id = ?
        AND state IN ('queued', 'preparing') AND granted = 0""",
               reason, question.task_id, question.question_id) == 1


def unapproved(connection: sqlite3.Connection, task_ids: tuple[str, ...]) -> int:
    """After a switch to approvals, questions queued without one wait for a decision."""
    found = questions.in_states(connection, ("queued", "preparing"))
    return sum(to_approval(connection, item, "policy_changed") for item in found
               if item.task_id in task_ids and item.approval == "free" and not item.granted)
