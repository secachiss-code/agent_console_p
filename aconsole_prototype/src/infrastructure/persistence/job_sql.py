"""SQL used by the D22 async job repository.

The claim is one conditional UPDATE. Its subquery chooses the oldest queued
row for one kind by ``(created_at_epoch_ms, job_id)``; the outer
``status = 'queued'`` guard means only one worker can turn that row into
``running``. A completion likewise updates only a running row, so a terminal
result is never overwritten.
"""

from __future__ import annotations

JOB_COLUMNS = (
    "job_id",
    "kind",
    "ref_id",
    "status",
    "progress_pct",
    "stage_label",
    "result_json",
    "error_json",
    "created_at_epoch_ms",
    "updated_at_epoch_ms",
)

_QUEUED_JOB_ID = " ".join(
    (
        "SELECT job_id FROM async_jobs",
        "WHERE kind = ? AND status = 'queued'",
        "ORDER BY created_at_epoch_ms, job_id LIMIT 1",
    )
)

CLAIM_NEXT = " ".join(
    (
        "UPDATE async_jobs SET status = 'running', updated_at_epoch_ms = ?",
        f"WHERE job_id = ({_QUEUED_JOB_ID}) AND status = 'queued'",
        f"RETURNING {', '.join(JOB_COLUMNS)}",
    )
)

SELECT_JOB = (
    "SELECT job_id, kind, ref_id, status, progress_pct, stage_label,"
    " result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms"
    " FROM async_jobs WHERE job_id = ?"
)

INSERT_QUEUED = " ".join(
    (
        "INSERT INTO async_jobs (",
        "job_id, kind, ref_id, status, progress_pct, stage_label,",
        "result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, 'queued', 0, ?, NULL, NULL, ?, ?)",
        f"RETURNING {', '.join(JOB_COLUMNS)}",
    )
)

COMPLETE_RUNNING = " ".join(
    (
        "UPDATE async_jobs SET",
        "status = ?, progress_pct = ?, stage_label = ?,",
        "result_json = ?, error_json = NULL, updated_at_epoch_ms = ?",
        "WHERE job_id = ? AND status = 'running'",
        f"RETURNING {', '.join(JOB_COLUMNS)}",
    )
)

START_QUEUED = " ".join(
    (
        "UPDATE async_jobs SET status = 'running', updated_at_epoch_ms = ?",
        "WHERE job_id = ? AND status = 'queued'",
        f"RETURNING {', '.join(JOB_COLUMNS)}",
    )
)

__all__ = [
    "CLAIM_NEXT",
    "COMPLETE_RUNNING",
    "INSERT_QUEUED",
    "JOB_COLUMNS",
    "SELECT_JOB",
    "START_QUEUED",
]
