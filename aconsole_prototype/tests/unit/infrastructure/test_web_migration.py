"""Revision 0019 carries old web dialogs over without inventing what is not known (R01)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from infrastructure.persistence.migrations.state.upgrade import upgrade

pytestmark = pytest.mark.thread_unsafe

_TASK = """INSERT INTO web_tasks (task_id, provider_id, mode_id, title, goal, prompt, state,
    updated_at_epoch_ms, origin_session, hold)
    VALUES (?, 'kimi', 'chat', 'T', 'g', ?, ?, 50, ?, ?)"""
_MESSAGE = "INSERT INTO web_messages VALUES (?, ?, ?, ?, '[]', ?)"


def _old_dialogs(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        for task, prompt, state, origin, hold in (
                ("t_imported", "P2", "imported", "", ""),
                ("t_draft", "P", "draft", "", ""),
                ("t_approval", "P", "draft", "s1", "approval"),
                ("t_refused", "P", "draft", "s1", "refused"),
                ("t_sent", "P", "sent", "", ""),
                ("t_gap", "P", "imported", "", ""),
                ("t_concept", "R", "imported", "concept:c1", "")):
            connection.execute(_TASK, (task, prompt, state, origin, hold)).close()
        for row in (("t_imported", "question", "question", "Q1", 1),
                    ("t_imported", "a1", "answer", "A1", 2),
                    ("t_imported", "q2", "question", "Q2", 3),
                    ("t_draft", "question", "question", "Q", 1),
                    ("t_approval", "question", "question", "Q", 1),
                    ("t_refused", "question", "question", "Q", 1),
                    ("t_sent", "question", "question", "Q", 1),
                    ("t_gap", "question", "question", "Q1", 1),
                    ("t_gap", "q2", "question", "Q2", 2),
                    ("t_gap", "a2", "answer", "A2", 3),
                    ("t_concept", "question", "question", "Задача", 1),
                    ("t_concept", "a1", "answer", "```aconsole", 2),
                    ("t_concept", "q2", "question", "Результаты инструментов AConsole:", 3),
                    ("t_concept", "a2", "answer", "Итог", 4)):
            connection.execute(_MESSAGE, row).close()


def test_old_dialogs_get_questions_and_unknown_fates_wait_for_a_person(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    upgrade(path, "0018")
    _old_dialogs(path)
    upgrade(path)
    upgrade(path)
    with closing(sqlite3.connect(path)) as connection:
        questions: list[tuple[object, ...]] = connection.execute(
            """SELECT task_id, question_id, seq, turn, state, reason, prompt, answer_id
            FROM web_questions ORDER BY task_id, seq""").fetchall()
        answers: list[tuple[object, ...]] = connection.execute(
            """SELECT task_id, message_id, question_id FROM web_messages WHERE role = 'answer'
            ORDER BY task_id, message_id""").fetchall()
    assert questions == [
        ("t_approval", "question", 1, "agent", "approval", "", "P", ""),
        ("t_concept", "question", 1, "human", "answered", "", "Задача", "a1"),
        ("t_concept", "q2", 2, "tool_results", "answered", "", "R", "a2"),
        ("t_draft", "question", 1, "human", "needs_user", "migrated", "P", ""),
        ("t_gap", "question", 1, "human", "cancelled", "migrated_unanswered", "Q1", ""),
        ("t_gap", "q2", 2, "human", "answered", "", "P", "a2"),
        ("t_imported", "question", 1, "human", "answered", "", "Q1", "a1"),
        ("t_imported", "q2", 2, "human", "uncertain", "migrated", "P2", ""),
        ("t_refused", "question", 1, "agent", "cancelled", "refused", "P", ""),
        ("t_sent", "question", 1, "human", "uncertain", "migrated", "P", ""),
    ]
    assert answers == [("t_concept", "a1", "question"), ("t_concept", "a2", "q2"),
                       ("t_gap", "a2", "q2"), ("t_imported", "a1", "question")]


@pytest.mark.parametrize("start", ["0015", "0016", "0017", "0018"])
def test_every_earlier_revision_reaches_the_head(tmp_path: Path, start: str) -> None:
    path = tmp_path / "state.db"
    upgrade(path, start)
    upgrade(path)
    upgrade(path)
    with closing(sqlite3.connect(path)) as connection:
        version: object = connection.execute(  # pyright: ignore[reportAny]
            "SELECT version_num FROM alembic_version").fetchone()
        names: list[tuple[object, ...]] = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    tables = {str(row[0]) for row in names}
    assert version == ("0028",)
    assert {"web_questions", "web_attempts", "web_messages", "web_tasks"} <= tables
