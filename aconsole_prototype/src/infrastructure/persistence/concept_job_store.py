"""Answers of a web model still to work on. Writers run in the caller's transaction.

A job is written in the transaction that saves the answer, so an answer saved
before a crash is worked on after the restart, once.
"""

from __future__ import annotations

import sqlite3
from typing import NamedTuple

from infrastructure.persistence.web_sql import cell, now_ms, rows, run


class ConceptJob(NamedTuple):
    task_id: str
    answer_id: str
    slug: str
    question_id: str
    base_revision: int


def add(connection: sqlite3.Connection, job: ConceptJob) -> None:
    _ = run(connection, """INSERT INTO concept_jobs (task_id, answer_id, slug, question_id,
        base_revision, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(task_id, answer_id) DO NOTHING""",
            job.task_id, job.answer_id, job.slug, job.question_id, job.base_revision, now_ms())


def open_jobs(connection: sqlite3.Connection, task_id: str = "") -> tuple[ConceptJob, ...]:
    """Jobs not done, of one dialog or of all of them, the oldest first."""
    found = rows(connection, """SELECT task_id, answer_id, slug, question_id, base_revision
        FROM concept_jobs WHERE stage = 'new' AND (?1 = '' OR task_id = ?1)
        ORDER BY created_at_epoch_ms LIMIT 100""", (task_id,))
    return tuple(ConceptJob(str(row[0]), str(row[1]), str(row[2]), str(row[3]),
                            int(str(row[4]))) for row in found)


def busy(connection: sqlite3.Connection, task_id: str) -> bool:
    return cell(connection,
                "SELECT 1 FROM concept_jobs WHERE task_id = ? AND stage = 'new' LIMIT 1",
                (task_id,)) is not None


def finish(connection: sqlite3.Connection, job: ConceptJob) -> bool:
    return run(connection, """UPDATE concept_jobs SET stage = 'done' WHERE task_id = ?
        AND answer_id = ? AND stage = 'new'""", job.task_id, job.answer_id) == 1
