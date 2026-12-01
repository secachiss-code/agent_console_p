"""Small transaction-scoped D22 transitions for a known job id.

``start_queued_job`` moves one named queued row to running on the caller's
connection. It never begins or commits a transaction, so K05 can start and
complete a research job inside the same commit as its concept revision.
"""

from __future__ import annotations

import sqlite3

from domain.entities.job import Job
from infrastructure.persistence.job_access import one
from infrastructure.persistence.job_mapper import row_to_job
from infrastructure.persistence.job_sql import START_QUEUED
from infrastructure.persistence.job_validation import required_now, required_text


def start_queued_job(
    connection: sqlite3.Connection,
    project_id: str,
    job_id: str,
    now_ms: int,
) -> Job | None:
    """Move ``job_id`` from queued to running, or return ``None``."""
    _ = required_text(project_id, "project_id")
    _ = required_text(job_id, "job_id")
    _ = required_now(now_ms)
    row = one(connection, START_QUEUED, (now_ms, job_id))
    return None if row is None else row_to_job(row, project_id)


__all__ = ["start_queued_job"]
