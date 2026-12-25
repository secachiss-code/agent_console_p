"""Files that go to web models as they are. Writers run in the caller's transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing

from contracts.web_dto import WebTaskView
from contracts.web_work_dto import WebFileView
from infrastructure.persistence.web_sql import cell, now_ms, rows, run

_UNUSED_MS = 24 * 3600 * 1000


def add(
    connection: sqlite3.Connection, session_id: str, file: WebFileView, data: bytes,
) -> None:
    """Keep ``data``; files added a day ago and never sent with a question go."""
    now = now_ms()
    _ = run(connection, """DELETE FROM web_files WHERE created_at_epoch_ms < ?
        AND file_id NOT IN (SELECT file_id FROM web_question_files)
        AND file_id NOT IN (SELECT file_id FROM web_received)
        AND file_id NOT IN (SELECT file_id FROM web_calls)""", now - _UNUSED_MS)
    connection.execute("INSERT INTO web_files VALUES (?, ?, ?, ?, ?, ?, ?)", (
        file.file_id, session_id, file.name, file.mime, file.size, data, now)).close()


def known(connection: sqlite3.Connection, session_id: str, files: Iterable[str]) -> bool:
    return all(cell(connection, "SELECT 1 FROM web_files WHERE file_id = ? AND session_id = ?",
                    (file, session_id)) is not None for file in files)


def attach(
    connection: sqlite3.Connection, task_id: str, question_id: str, files: Iterable[str],
    own: bool,
) -> None:
    """``own``: added by the person to this question; others come with its text."""
    if not own:
        _ = run(connection, """DELETE FROM web_question_files WHERE task_id = ?
            AND question_id = ? AND own = 0""", task_id, question_id)
    for file in files:
        _ = run(connection, """INSERT INTO web_question_files (task_id, question_id, file_id, own)
            VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING""", task_id, question_id, file, int(own))


def attached(
    connection: sqlite3.Connection, task_id: str, question_id: str, own: bool = False,
) -> tuple[WebFileView, ...]:
    """Everything that goes with a question, or only what its person has added."""
    return _views(rows(connection, """SELECT f.file_id, f.name, f.mime, f.size
        FROM web_question_files l JOIN web_files f USING (file_id)
        WHERE l.task_id = ? AND l.question_id = ? AND l.own >= ? ORDER BY l.own DESC, l.rowid""",
                       (task_id, question_id, int(own))))


def receive(
    connection: sqlite3.Connection, task: WebTaskView, question_id: str, file: WebFileView,
    data: bytes,
) -> bool:
    """Keep a file made by the site with the answer to a question; once per ``file_id``."""
    if cell(connection, "SELECT 1 FROM web_questions WHERE task_id = ? AND question_id = ?",
            (task.task_id, question_id)) is None:
        return False
    if cell(connection, "SELECT 1 FROM web_files WHERE file_id = ?", (file.file_id,)) is None:
        add(connection, task.session_id, file, data)
        _ = run(connection, "INSERT INTO web_received VALUES (?, ?, ?)",
                file.file_id, task.task_id, question_id)
    return True


def received(
    connection: sqlite3.Connection, task_id: str, question_id: str,
) -> tuple[WebFileView, ...]:
    return _views(rows(connection, """SELECT f.file_id, f.name, f.mime, f.size
        FROM web_received r JOIN web_files f USING (file_id)
        WHERE r.task_id = ? AND r.question_id = ? ORDER BY r.rowid""", (task_id, question_id)))


def _views(found: Iterable[tuple[object, ...]]) -> tuple[WebFileView, ...]:
    return tuple(WebFileView(file_id=str(row[0]), name=str(row[1]), mime=str(row[2]),
                             size=int(str(row[3]))) for row in found)


def size_of(connection: sqlite3.Connection, file_id: str) -> int:
    return int(str(cell(connection, "SELECT size FROM web_files WHERE file_id = ?",
                        (file_id,)) or 0))


def part(connection: sqlite3.Connection, file_id: str, offset: int, size: int) -> bytes:
    with closing(connection.execute("SELECT substr(data, ?, ?) FROM web_files WHERE file_id = ?",
                                    (offset + 1, size, file_id))) as cursor:
        row: tuple[object, ...] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return row[0] if row is not None and isinstance(row[0], bytes) else b""
