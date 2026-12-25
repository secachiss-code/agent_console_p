"""Attempts of the browser extension on one question. Writers run in the caller's transaction.

The right to click send is written once for a question. A repeat of
``begin_send`` reads that fact back and never grants a second click.
"""

from __future__ import annotations

import sqlite3
from typing import NamedTuple

from application.use_cases.web_delivery_rules import LEASE_MS, SUBMIT_MS
from application.use_cases.web_question_dto import WebQuestion, digest
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence.web_sql import now_ms, rows, run


class Grant(NamedTuple):
    state: str
    granted: bool
    reason: str


def queued_heads(connection: sqlite3.Connection) -> tuple[WebQuestion, ...]:
    """Heads of open dialogs that wait for a browser, the oldest first."""
    found = rows(connection, """SELECT t.task_id FROM web_tasks t WHERE t.closed = 0
        AND (SELECT q.state FROM web_questions q WHERE q.task_id = t.task_id
             AND q.state NOT IN ('answered', 'cancelled')
             ORDER BY CASE WHEN q.state IN ('preparing', 'needs_user', 'submitting', 'sent',
                 'uncertain') THEN 0 WHEN q.turn = 'tool_results' THEN 1 ELSE 2 END, q.seq
             LIMIT 1) = 'queued'
        ORDER BY t.updated_at_epoch_ms LIMIT 50""")
    heads = (questions.head(connection, str(row[0])) for row in found)
    return tuple(item for item in heads if item is not None)


def start(
    connection: sqlite3.Connection, question: WebQuestion, instance: str, prompt: str,
) -> str | None:
    """Claim ``question`` for one attempt with ``prompt`` fixed; ``None`` if another took it."""
    # The reason stays: an agent's question queued without approval is known by it.
    if questions.move(connection, question, "claim", question.reason) is None:
        return None
    attempt, now = IdGenerator.attempt_id(), now_ms()
    _ = run(connection, """UPDATE web_questions SET attempt_id = ?, prompt = ?
        WHERE task_id = ? AND question_id = ?""",
            attempt, prompt, question.task_id, question.question_id)
    _ = run(connection, """INSERT INTO web_attempts (attempt_id, task_id, question_id, instance,
        lease_until_epoch_ms, prompt_digest, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            attempt, question.task_id, question.question_id, instance, now + LEASE_MS,
            digest(prompt), now)
    return attempt


def current(
    connection: sqlite3.Connection, task_id: str, question_id: str, attempt_id: str,
) -> tuple[WebQuestion, int] | None:
    """The question while ``attempt_id`` is its attempt, with the end of the lease."""
    question = questions.find(connection, task_id, question_id)
    if question is None or not attempt_id or question.attempt_id != attempt_id:
        return None
    found = rows(connection, "SELECT lease_until_epoch_ms FROM web_attempts WHERE attempt_id = ?",
                 (attempt_id,))
    return (question, int(str(found[0][0]))) if found else None


def renew(connection: sqlite3.Connection, task_id: str, question_id: str, attempt: str) -> str:
    held = current(connection, task_id, question_id, attempt)
    if held is None:
        return "stale"
    question, until = held
    if question.state != "preparing" or until < now_ms():
        return question.state
    _ = run(connection, "UPDATE web_attempts SET lease_until_epoch_ms = ? WHERE attempt_id = ?",
            now_ms() + LEASE_MS, attempt)
    return question.state


def begin_send(
    connection: sqlite3.Connection, task_id: str, question_id: str, attempt: str,
) -> Grant:
    """Grant the one click for this question, or tell why there is none."""
    question = questions.find(connection, task_id, question_id)
    if question is None:
        return Grant("cancelled", False, "deleted")
    held = current(connection, task_id, question_id, attempt)
    if question.granted:
        return Grant(question.state, False, "already_granted")
    if held is None:
        return Grant(question.state, False, "stale_attempt")
    if question.state != "preparing" or held[1] < now_ms():
        return Grant(question.state, False, "lease_expired")
    now = now_ms()
    changed = run(connection, """UPDATE web_questions SET state = 'submitting', granted = 1,
        reason = '', resolution = '', updated_at_epoch_ms = ? WHERE task_id = ? AND question_id = ?
        AND state = 'preparing' AND granted = 0 AND attempt_id = ?""",
                  now, task_id, question_id, attempt)
    if changed != 1:
        return Grant(question.state, False, "stale_attempt")
    _ = run(connection, "UPDATE web_attempts SET granted_at_epoch_ms = ? WHERE attempt_id = ?",
            now, attempt)
    return Grant("submitting", True, "")


def report(
    connection: sqlite3.Connection, task_id: str, question_id: str, attempt: str, event: str,
    reason: str,
) -> str:
    """``needs_user``, ``sent`` or ``uncertain`` seen by the attempt that holds the question."""
    held = current(connection, task_id, question_id, attempt)
    if held is None:
        return "stale"
    question = held[0]
    moved = questions.move(connection, question, event, reason)
    if moved is not None:
        _ = run(connection, "UPDATE web_attempts SET outcome = ? WHERE attempt_id = ?",
                event, attempt)
    return moved or question.state


def release_expired(connection: sqlite3.Connection) -> int:
    """Leases that ran out go back to the queue; clicks never confirmed become uncertain."""
    now, changed = now_ms(), 0
    for question in questions.in_states(connection, ("preparing", "submitting")):
        found = rows(connection, """SELECT lease_until_epoch_ms, granted_at_epoch_ms
            FROM web_attempts WHERE attempt_id = ?""", (question.attempt_id,))
        until, granted_at = (int(str(found[0][0])), int(str(found[0][1]))) if found else (0, 0)
        if question.state == "preparing" and until < now:
            changed += questions.move(connection, question, "expire") is not None
        elif question.state == "submitting" and granted_at + SUBMIT_MS < now:
            changed += questions.move(
                connection, question, "uncertain", "no_confirmation") is not None
    return changed


def requeue(connection: sqlite3.Connection, task_ids: tuple[str, ...]) -> int:
    """Prepared attempts of these dialogs start again with a text made anew."""
    found = questions.in_states(connection, ("preparing",))
    return sum(questions.move(connection, item, "expire", "prepared_again") is not None
               for item in found if item.task_id in task_ids and not item.granted)


def revoke(connection: sqlite3.Connection, task_ids: tuple[str, ...], reason: str) -> int:
    """Prepared attempts of these dialogs lose their claim before any click was granted."""
    changed = 0
    for question in questions.in_states(connection, ("preparing",)):
        if question.task_id in task_ids and not question.granted:
            changed += questions.move(connection, question, "revoke", reason) is not None
    return changed
