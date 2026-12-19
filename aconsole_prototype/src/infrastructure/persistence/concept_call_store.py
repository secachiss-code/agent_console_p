"""Tool calls of a web model and the decisions about them. Writers run in the caller's
transaction.

A call is named by its answer and its place in it, so working on the same
answer again adds nothing. Checks of a dialog run on the waiting rows by their
state, never on a limited list.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import NamedTuple

import msgspec

from contracts.concept_dto import ConceptCallView
from infrastructure.persistence.web_sql import cell, now_ms, rows, run

_CALL = msgspec.json.Decoder(ConceptCallView)
_JSON = """json_object('call_id', call_id, 'task_id', task_id, 'tool', tool,
    'args', args_json, 'state', state, 'result', result,
    'reported', json(CASE reported_to WHEN '' THEN 'false' ELSE 'true' END),
    'base_revision', base_revision, 'answer_id', answer_id, 'decided', decided,
    'file', json(CASE result_kind WHEN 'file' THEN 'true' ELSE 'false' END))"""
_VIEW = """SELECT json_object('call_id', call_id, 'task_id', task_id, 'tool', tool,
    'args', args_json, 'state', state, 'result', result,
    'reported', json(CASE reported_to WHEN '' THEN 'false' ELSE 'true' END),
    'base_revision', base_revision, 'answer_id', answer_id, 'decided', decided,
    'file', json(CASE result_kind WHEN 'file' THEN 'true' ELSE 'false' END)) FROM concept_calls"""
_RELEASED = """(c.reported_to = '' OR EXISTS (SELECT 1 FROM web_questions q
    WHERE q.task_id = c.task_id AND q.question_id = c.reported_to
    AND q.state = 'cancelled' AND q.granted = 0))"""
"""A result not yet sent: never bound, or bound to a question cancelled before any click."""


class NewCall(NamedTuple):
    tool: str
    args: str
    state: str
    result: str
    kind: str


def add_calls(
    connection: sqlite3.Connection, slug: str, task_id: str, answer_id: str, base: int,
    calls: Sequence[NewCall],
) -> int:
    added = 0
    for index, call in enumerate(calls):
        added += run(connection, """INSERT INTO concept_calls (call_id, slug, task_id, answer_id,
            ordinal, tool, args_json, state, result, result_kind, base_revision,
            created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(call_id) DO NOTHING""",
                     f"{task_id}.{answer_id}.{index}", slug, task_id, answer_id, index,
                     call.tool, call.args, call.state, call.result, call.kind, base, now_ms())
    return added


def find_call(connection: sqlite3.Connection, call_id: str) -> ConceptCallView | None:
    found = rows(connection, f"{_VIEW} WHERE call_id = ?", (call_id,))
    return _CALL.decode(str(found[0][0])) if found else None


def visible_calls(connection: sqlite3.Connection, task_id: str) -> tuple[ConceptCallView, ...]:
    """Every waiting proposal of a dialog, and the latest 200 others, in their order."""
    found = rows(connection, """SELECT body FROM (
        SELECT * FROM (SELECT (json_object(
            'call_id', call_id, 'task_id', task_id, 'tool', tool,
            'args', args_json, 'state', state, 'result', result,
            'reported', json(CASE reported_to WHEN '' THEN 'false' ELSE 'true' END),
            'base_revision', base_revision, 'answer_id', answer_id, 'decided', decided,
            'file', json(CASE result_kind WHEN 'file' THEN 'true' ELSE 'false' END))) AS body,
            created_at_epoch_ms AS at, call_id
            FROM concept_calls WHERE task_id = ?1 AND state = 'pending')
        UNION ALL SELECT * FROM (SELECT (json_object(
            'call_id', call_id, 'task_id', task_id, 'tool', tool,
            'args', args_json, 'state', state, 'result', result,
            'reported', json(CASE reported_to WHEN '' THEN 'false' ELSE 'true' END),
            'base_revision', base_revision, 'answer_id', answer_id, 'decided', decided,
            'file', json(CASE result_kind WHEN 'file' THEN 'true' ELSE 'false' END))) AS body,
            created_at_epoch_ms AS at, call_id
            FROM concept_calls WHERE task_id = ?1 AND state != 'pending'
            ORDER BY created_at_epoch_ms DESC, call_id DESC LIMIT 200))
        ORDER BY at, call_id""", (task_id,))
    return tuple(_CALL.decode(str(row[0])) for row in found)


def pending(connection: sqlite3.Connection, task_id: str) -> bool:
    return cell(connection,
                "SELECT 1 FROM concept_calls WHERE task_id = ? AND state = 'pending' LIMIT 1",
                (task_id,)) is not None


def unsent(connection: sqlite3.Connection, task_id: str) -> tuple[ConceptCallView, ...]:
    """Results that have not gone back to the model yet, in the order of their answers."""
    found = rows(connection, """SELECT json_object(
        'call_id', call_id, 'task_id', task_id, 'tool', tool,
        'args', args_json, 'state', state, 'result', result,
        'reported', json(CASE reported_to WHEN '' THEN 'false' ELSE 'true' END),
        'base_revision', base_revision, 'answer_id', answer_id, 'decided', decided,
        'file', json(CASE result_kind WHEN 'file' THEN 'true' ELSE 'false' END))
        FROM concept_calls c
        WHERE c.task_id = ? AND c.state NOT IN ('pending', 'stale')
        AND (c.reported_to = '' OR EXISTS (
        SELECT 1 FROM web_questions q WHERE q.task_id = c.task_id AND q.question_id = c.reported_to
        AND q.state = 'cancelled' AND q.granted = 0))
        ORDER BY c.created_at_epoch_ms, c.ordinal""", (task_id,))
    return tuple(_CALL.decode(str(row[0])) for row in found)


def bound_to(connection: sqlite3.Connection, task_id: str, question_id: str) -> tuple[str, ...]:
    found = rows(connection, "SELECT call_id FROM concept_calls WHERE task_id = ? "
                 + "AND reported_to = ? ORDER BY created_at_epoch_ms, ordinal",
                 (task_id, question_id))
    return tuple(str(row[0]) for row in found)


def bind(connection: sqlite3.Connection, call_ids: Sequence[str], question_id: str) -> None:
    for call_id in call_ids:
        _ = run(connection, "UPDATE concept_calls SET reported_to = ? WHERE call_id = ?",
                question_id, call_id)


def finish(
    connection: sqlite3.Connection, call_id: str, state: str, result: str, decided: str,
) -> bool:
    """Close a waiting proposal; ``False`` when it was no longer waiting."""
    return run(connection, """UPDATE concept_calls SET state = ?, result = ?, decided = ?
        WHERE call_id = ? AND state = 'pending'""", state, result, decided, call_id) == 1

