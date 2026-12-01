"""Insert one queued D22 job inside the caller's writer transaction.

The K04 research writer reserves an idempotency row and the queued job in the
same ``SqliteWriterThread`` callback, so a failure of either statement rolls
both back. This module keeps the insert out of the D22 claim/completion facade
without hiding the SQL from ``persistence``.
"""

from __future__ import annotations

import sqlite3

from domain.entities.job import Job
from domain.enums.domain_enums import JobKind
from infrastructure.persistence.job_access import begin, commit, one, rollback
from infrastructure.persistence.job_mapper import row_to_job
from infrastructure.persistence.job_sql import INSERT_QUEUED
from infrastructure.persistence.job_validation import (
    coerce_job_kind,
    required_now,
    required_text,
)


def insert_queued_job(
    conn: sqlite3.Connection,
    project_id: str,
    job_id: str,
    kind: JobKind,
    ref_id: str,
    now_ms: int,
    *,
    stage_label: str = "queued",
) -> Job:
    """Insert one queued job and return its mapped row.

    The function reuses an open transaction. Otherwise it owns one
    ``BEGIN IMMEDIATE`` / ``COMMIT`` pair, matching the D22 claim semantics.
    """
    _ = required_text(project_id, "project_id")
    _ = required_text(job_id, "job_id")
    chosen = coerce_job_kind(kind)
    _ = required_text(ref_id, "ref_id")
    _ = required_now(now_ms)
    _ = required_text(stage_label, "stage_label")
    parameters: tuple[object, ...] = (
        job_id,
        chosen.value,
        ref_id,
        stage_label,
        now_ms,
        now_ms,
    )
    owned = begin(conn)
    try:
        row = one(conn, INSERT_QUEUED, parameters)
        if row is None:
            raise sqlite3.IntegrityError("queued async_jobs row was not returned")
        job = row_to_job(row, project_id)
    except BaseException:
        rollback(conn, owned)
        raise
    commit(conn, owned)
    return job


__all__ = ["insert_queued_job"]
