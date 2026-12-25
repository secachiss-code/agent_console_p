"""A conversation that moved from one site to another: the messages before the move."""

from __future__ import annotations

import sqlite3

import msgspec

from contracts.web_dto import WebMessageView
from infrastructure.persistence.web_sql import rows

_MESSAGES = msgspec.json.Decoder(WebMessageView)
_MOVES = 20
"""How many moves back are followed."""


def earlier(connection: sqlite3.Connection, task_id: str) -> tuple[WebMessageView, ...]:
    """What ``task_id`` took over, oldest first; later messages of the old dialog stay there."""
    found: tuple[WebMessageView, ...] = ()
    child = task_id
    for _ in range(_MOVES):
        link = rows(connection, """SELECT p.task_id, (SELECT MIN(m.created_at_epoch_ms)
            FROM web_messages m WHERE m.task_id = t.task_id)
            FROM web_tasks t JOIN web_tasks p ON p.task_id = t.continues
            WHERE t.task_id = ?""", (child,))
        if not link:
            break
        child = str(link[0][0])
        found = _until(connection, child, link[0][1]) + found
    return found


def thread(connection: sqlite3.Connection, task_id: str) -> tuple[WebMessageView, ...]:
    """The whole conversation up to now, the parts on other sites included."""
    return earlier(connection, task_id) + _until(connection, task_id, None)


def _until(
    connection: sqlite3.Connection, task_id: str, moved_at: object,
) -> tuple[WebMessageView, ...]:
    end = 2**62 if moved_at is None else int(str(moved_at))
    found = rows(connection, """SELECT json_object('message_id', m.message_id, 'role', m.role,
        'text', m.text, 'created_at_ms', m.created_at_epoch_ms, 'question_id', m.question_id,
        'provider_id', t.provider_id)
        FROM web_messages m JOIN web_tasks t ON t.task_id = m.task_id
        WHERE m.task_id = ? AND m.created_at_epoch_ms <= ?
        ORDER BY m.rowid DESC LIMIT 200""", (task_id, end))
    return tuple(_MESSAGES.decode(str(row[0])) for row in reversed(found))
