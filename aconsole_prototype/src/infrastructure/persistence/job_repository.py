"""Claim the next queued async job for one project and kind.

``claim_next`` runs one conditional UPDATE. The subquery picks the oldest
queued row by ``(created_at_epoch_ms, job_id)`` and the outer guard changes it
only while it is still queued, so two workers racing on one row produce one
winner and one ``None``. The project id names the state database selected by
D15; this repository never opens a second database.

``complete_job`` changes only a running row. A duplicate completion therefore
returns the stored terminal row without replacing its result. A provider that
needs a user action is stored as ``failed`` with an ``action_required``
outcome in ``result_json``; ``poll_job`` exposes that outcome without widening
the ``status`` CHECK constraint.
"""

from __future__ import annotations

import sqlite3
from typing import final

from domain.entities.job import Job
from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobKind, JobOutcomeKind, JobStatus
from infrastructure.persistence.job_access import (
    begin,
    commit,
    load_job,
    one,
    rollback,
)
from infrastructure.persistence.job_mapper import row_to_job
from infrastructure.persistence.job_sql import CLAIM_NEXT, COMPLETE_RUNNING
from infrastructure.persistence.job_validation import (
    coerce_job_kind,
    coerce_outcome,
    required_now,
    required_progress,
    required_text,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def claim_next(
    conn: sqlite3.Connection,
    project_id: str,
    kind: JobKind,
    now_ms: int,
) -> Job | None:
    """Move the oldest queued job of ``kind`` to running, or return ``None``."""
    _ = required_text(project_id, "project_id")
    chosen = coerce_job_kind(kind)
    _ = required_now(now_ms)
    owned = begin(conn)
    try:
        row = one(conn, CLAIM_NEXT, (now_ms, chosen.value))
        job = None if row is None else row_to_job(row, project_id)
    except BaseException:
        rollback(conn, owned)
        raise
    commit(conn, owned)
    return job


def complete_job(
    conn: sqlite3.Connection,
    project_id: str,
    job_id: str,
    outcome: JobOutcome | JobOutcomeKind | str,
    now_ms: int,
    *,
    progress_pct: int = 100,
    stage_label: str = "finished",
    result_json: str | None = None,
) -> Job | None:
    """Store a terminal outcome only while ``job_id`` is still running.

    ``result_json`` may carry the provider answer beside the typed outcome.
    When omitted, the compact :meth:`JobOutcome.to_json` payload is stored.
    """
    _ = required_text(project_id, "project_id")
    _ = required_text(job_id, "job_id")
    chosen = coerce_outcome(outcome)
    _ = required_now(now_ms)
    _ = required_progress(progress_pct)
    _ = required_text(stage_label, "stage_label")
    stored_result = (
        chosen.to_json()
        if result_json is None
        else required_text(
            result_json,
            "result_json",
        )
    )
    parameters: tuple[object, ...] = (
        chosen.terminal_status.value,
        progress_pct,
        stage_label,
        stored_result,
        now_ms,
        job_id,
    )
    owned = begin(conn)
    try:
        row = one(conn, COMPLETE_RUNNING, parameters)
        job = row_to_job(row, project_id) if row is not None else load_job(conn, job_id, project_id)
    except BaseException:
        rollback(conn, owned)
        raise
    commit(conn, owned)
    return job


def poll_job(
    conn: sqlite3.Connection,
    project_id: str,
    job_id: str,
) -> Job | None:
    """Read one job; ``Job.outcome`` classifies ``action_required``."""
    _ = required_text(project_id, "project_id")
    _ = required_text(job_id, "job_id")
    return load_job(conn, job_id, project_id)


def claim_queued_job(
    conn: sqlite3.Connection,
    project_id: str,
    kind: JobKind,
    now_ms: int,
) -> Job | None:
    """Compatibility name for the conditional queued-to-running claim."""
    return claim_next(conn, project_id, kind, now_ms)


@final
class JobRepository:
    """A D22 facade for direct callers and the serialized project writer."""

    def claim_next(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        kind: JobKind,
        now_ms: int,
    ) -> Job | None:
        return claim_next(conn, project_id, kind, now_ms)

    async def claim_next_async(
        self,
        writer: SqliteWriterThread,
        project_id: str,
        kind: JobKind,
        now_ms: int,
    ) -> Job | None:
        def operation(connection: sqlite3.Connection) -> Job | None:
            return claim_next(connection, project_id, kind, now_ms)

        return await writer.submit(operation)

    def complete(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        job_id: str,
        outcome: JobOutcome | JobOutcomeKind | str,
        now_ms: int,
    ) -> Job | None:
        return complete_job(conn, project_id, job_id, outcome, now_ms)

    async def complete_async(
        self,
        writer: SqliteWriterThread,
        project_id: str,
        job_id: str,
        outcome: JobOutcome | JobOutcomeKind | str,
        now_ms: int,
    ) -> Job | None:
        def operation(connection: sqlite3.Connection) -> Job | None:
            return complete_job(connection, project_id, job_id, outcome, now_ms)

        return await writer.submit(operation)

    def poll(self, conn: sqlite3.Connection, project_id: str, job_id: str) -> Job | None:
        return poll_job(conn, project_id, job_id)


__all__ = [
    "Job",
    "JobOutcome",
    "JobOutcomeKind",
    "JobRepository",
    "JobStatus",
    "claim_next",
    "claim_queued_job",
    "coerce_job_kind",
    "coerce_outcome",
    "complete_job",
    "poll_job",
]
