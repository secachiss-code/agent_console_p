"""SQLite writer for the K10 ``review_diff`` job.

The writer reuses K04's idempotency shape: one ``operation_replays`` row per
project request id stores the digest of the redacted diff and the created job
id. The same request with the same digest returns that job; a different digest
is refused before a second row is written. The provider answer is stored in
``result_json`` beside the typed D22 outcome, so readers can consume the review
without touching the worktree.
"""

from __future__ import annotations

import sqlite3
from typing import final

from application.use_cases.request_second_opinion import review_digest
from application.use_cases.submit_research_dto import JobRef
from core.tools.json_serializer import JsonSerializer
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus
from infrastructure.persistence import review_job_store_support as support
from infrastructure.persistence.job_repository import complete_job, poll_job
from infrastructure.persistence.job_transition_ops import start_queued_job
from infrastructure.persistence.queued_job_insert import insert_queued_job
from infrastructure.persistence.replay_store import insert_replay, load_replay
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.research.api_research_provider_dto import ProviderOutcome


@final
class SqliteReviewJobUnitOfWork:
    """A project-scoped writer for one idempotent review job."""

    def __init__(self, project_id: str, writer: SqliteWriterThread) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer

    @property
    def project_id(self) -> str:
        return self._project_id

    async def submit(
        self,
        project_id: str,
        request_id: str,
        kind: str,
        content: str,
    ) -> JobRef:
        """Return the stored review job for ``content`` or insert one queued row."""
        if project_id != self._project_id:
            support.unauthorized(project_id, self._project_id)
        if kind != JobKind.REVIEW_DIFF.value:
            support.invalid("review job kind must be review_diff", check="kind")
        safe_request_id = support.required_text(request_id, "request_id")
        digest = review_digest(support.required_text(content, "content"))
        return await self._writer.submit(
            lambda connection: self._submit(connection, safe_request_id, digest),
        )

    async def claim(self, project_id: str, job_id: str) -> Job | None:
        """Move this queued job to running, or return its current row."""
        support.require_scoped(project_id, self._project_id)
        safe_job_id = support.required_text(job_id, "job_id")
        return await self._writer.submit(
            lambda connection: self._claim(connection, safe_job_id),
        )

    async def finish(
        self,
        project_id: str,
        job_id: str,
        outcome: ProviderOutcome,
    ) -> Job | None:
        """Store the provider answer beside the terminal job outcome."""
        support.require_scoped(project_id, self._project_id)
        safe_job_id = support.required_text(job_id, "job_id")
        payload = JsonSerializer.dumps(support.result_payload(outcome))
        return await self._writer.submit(
            lambda connection: self._finish(connection, safe_job_id, outcome, payload),
        )

    async def read(self, project_id: str, job_id: str) -> Job | None:
        """Read one stored review job for this project."""
        support.require_scoped(project_id, self._project_id)
        safe_job_id = support.required_text(job_id, "job_id")
        return await self._writer.submit(
            lambda connection: poll_job(connection, self._project_id, safe_job_id),
        )

    def _submit(
        self,
        connection: sqlite3.Connection,
        request_id: str,
        digest: str,
    ) -> JobRef:
        scope = support.scope_key(self._project_id)
        record = load_replay(connection, support.OPERATION, scope, request_id)
        if record is not None:
            if record.request_digest != digest:
                support.request_conflict(request_id)
            job = poll_job(connection, self._project_id, support.job_id_from(record))
            if job is None:
                support.bad_outcome()
            return support.job_ref(job, created=False, digest=record.request_digest)
        job_id = _job_id()
        now = support.now_ms()
        insert_replay(
            connection,
            support.OPERATION,
            scope,
            request_id,
            digest,
            support.encode_outcome(job_id),
            now,
        )
        job = insert_queued_job(
            connection,
            self._project_id,
            job_id,
            JobKind.REVIEW_DIFF,
            request_id,
            now,
        )
        return support.job_ref(job, created=True, digest=digest)

    def _claim(self, connection: sqlite3.Connection, job_id: str) -> Job | None:
        job = poll_job(connection, self._project_id, job_id)
        if job is None:
            return None
        if job.status is JobStatus.QUEUED:
            return start_queued_job(
                connection,
                self._project_id,
                job_id,
                support.now_ms(),
            )
        return job

    def _finish(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        outcome: ProviderOutcome,
        payload: str,
    ) -> Job | None:
        return complete_job(
            connection,
            self._project_id,
            job_id,
            outcome.to_job_outcome(),
            support.now_ms(),
            result_json=payload,
        )


def _job_id() -> str:
    from core.tools.id_generator import IdGenerator

    return IdGenerator.job_id()


__all__ = ["SqliteReviewJobUnitOfWork"]
