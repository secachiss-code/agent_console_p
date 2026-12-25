"""Estimated tokens of web dialogs by site. They never join the exact numbers of the CLIs."""

from __future__ import annotations

import sqlite3

from application.use_cases.token_estimate import estimate_tokens
from contracts.web_work_dto import WebUsageRow
from infrastructure.persistence.web_sql import now_ms, rows, run

_HOUR = 3600 * 1000
_WENT = "(q.granted = 1 OR q.state IN ('sent', 'answered'))"


def fill(connection: sqlite3.Connection, limit: int = 300) -> int:
    """Estimate questions sent before the counting began; the number filled."""
    found = rows(connection, f"""SELECT q.task_id, q.question_id, q.sent_tokens, q.prompt,
        COALESCE(a.text, '') FROM web_questions q LEFT JOIN web_messages a
        ON a.task_id = q.task_id AND a.message_id = q.answer_id
        WHERE {_WENT} AND ((q.sent_tokens = 0 AND q.prompt <> '')
            OR (q.answer_tokens = 0 AND a.text IS NOT NULL)) LIMIT ?""", (limit,))
    for task, question, sent, prompt, answer in found:
        _ = run(connection, """UPDATE web_questions SET sent_tokens = ?, answer_tokens = ?
            WHERE task_id = ? AND question_id = ?""",
                int(str(sent)) or estimate_tokens(str(prompt)), estimate_tokens(str(answer)),
                str(task), str(question))
    return len(found)


def read(
    connection: sqlite3.Connection, titles: dict[str, str], from_ms: int, to_ms: int,
    session_id: str,
) -> tuple[WebUsageRow, ...]:
    """The window counts the text of a dialog up to each question before the period cuts it."""
    now = now_ms()
    found = rows(connection, f"""WITH went AS (SELECT t.provider_id AS site, q.turn AS turn,
            q.created_at_epoch_ms AS at, q.sent_tokens AS sent, q.answer_tokens AS answer,
            SUM(q.sent_tokens + q.answer_tokens) OVER (PARTITION BY q.task_id ORDER BY q.seq)
                - q.answer_tokens AS context
            FROM web_questions q JOIN web_tasks t USING (task_id)
            WHERE {_WENT} AND (?3 = '' OR t.session_id = ?3)),
        ranged AS (SELECT *, at >= ?1 AND at < ?2 AS inside FROM went)
        SELECT site, SUM(inside AND turn <> 'tool_results'), SUM(inside AND turn = 'tool_results'),
            SUM(inside * sent), SUM(inside * answer), SUM(inside * context), SUM(at > ?4),
            SUM(at > ?5) FROM ranged GROUP BY site HAVING SUM(inside) > 0 OR SUM(at > ?5) > 0
        ORDER BY 4 DESC""", (from_ms, to_ms, session_id, now - 5 * _HOUR, now - 24 * _HOUR))
    numbers = [(str(row[0]), [int(str(value)) for value in row[1:]]) for row in found]
    return tuple(WebUsageRow(
        provider_id=site, title=titles.get(site, site), questions=row[0], service=row[1],
        sent=row[2], received=row[3], context=row[4], last_5h=row[5], last_24h=row[6])
        for site, row in numbers)
