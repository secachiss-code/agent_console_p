"""One conversation of a person that goes on over the dialogs of several sites.

Dialogs joined by ``continues`` are one conversation, whatever way they go: a
site may be left and taken up again. A branch in another session is one of its
own. ``unseen`` is what one site has not been told yet; a question
without an answer is no part of it.
"""

from __future__ import annotations

import sqlite3
from typing import NamedTuple

import msgspec

from contracts.web_dto import WebMessageView
from infrastructure.persistence.web_sql import rows

_MESSAGES = msgspec.json.Decoder(WebMessageView)
TALK = """WITH RECURSIVE talk(id) AS (SELECT ?1 UNION SELECT t.task_id FROM web_tasks t JOIN talk
    ON (t.continues = talk.id AND t.session_id = (SELECT o.session_id FROM web_tasks o
        WHERE o.task_id = ?1))
    OR t.task_id = (SELECT c.continues FROM web_tasks c WHERE c.task_id = talk.id))"""


class Said(NamedTuple):
    task_id: str
    question_id: str
    role: str
    provider_id: str
    text: str
    turn: str


def elsewhere(
    connection: sqlite3.Connection, task_id: str,
) -> tuple[tuple[str, WebMessageView], ...]:
    """Messages of the conversation from its other dialogs with their dialogs, oldest first."""
    found = rows(connection, f"""{TALK} SELECT json_object('message_id', m.message_id,
        'role', m.role, 'text', m.text, 'created_at_ms', m.created_at_epoch_ms,
        'question_id', m.question_id, 'provider_id', t.provider_id), m.task_id
        FROM web_messages m JOIN web_tasks t ON t.task_id = m.task_id
        WHERE m.task_id IN (SELECT id FROM talk) AND m.task_id <> ?1
        ORDER BY m.created_at_epoch_ms DESC, m.rowid DESC LIMIT 200""", (task_id,))
    return tuple((str(row[1]), _MESSAGES.decode(str(row[0]))) for row in reversed(found))


def unseen(
    connection: sqlite3.Connection, task_id: str, since_ms: int, own: bool,
) -> tuple[Said, ...]:
    """Questions answered after ``since_ms`` with their answers; ``own``: of this dialog too."""
    found = rows(connection, f"""{TALK} SELECT m.task_id, q.question_id, m.role, t.provider_id,
        m.text, q.turn FROM web_messages m JOIN web_tasks t ON t.task_id = m.task_id
        JOIN web_questions q ON q.task_id = m.task_id AND q.question_id =
            CASE m.role WHEN 'question' THEN m.message_id ELSE m.question_id END
        JOIN web_messages a ON a.task_id = q.task_id AND a.message_id = q.answer_id
        WHERE m.task_id IN (SELECT id FROM talk) AND (?3 = 1 OR m.task_id <> ?1)
            AND q.state = 'answered' AND a.created_at_epoch_ms > ?2
        ORDER BY m.created_at_epoch_ms, m.rowid""", (task_id, since_ms, int(own)))
    return tuple(Said(*(str(value) for value in row)) for row in found)


def dialog_of(
    connection: sqlite3.Connection, task_id: str, provider_id: str, mode_id: str,
) -> str | None:
    """The open dialog of this conversation on a site that already knows a part of it."""
    found = rows(connection, f"""{TALK} SELECT t.task_id FROM web_tasks t
        WHERE t.task_id IN (SELECT id FROM talk) AND t.provider_id = ?2 AND t.mode_id = ?3
            AND t.closed = 0 AND t.origin_session = ''
            AND (t.session_url <> '' OR EXISTS (SELECT 1 FROM web_questions q
                WHERE q.task_id = t.task_id AND q.state NOT IN ('answered', 'cancelled')))
        ORDER BY t.updated_at_epoch_ms DESC LIMIT 1""", (task_id, provider_id, mode_id))
    return str(found[0][0]) if found else None
