"""Transaction-scoped acceptance of a manual research result.

The caller supplies an open project-writer transaction. This module verifies
the job scope through K04's submit replay, resolves the concept slug, appends a
K01 revision, completes the D22 job, and records the import replay pointer.
The import replay is read first, so a repeat returns the committed revision.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.concept_revision_validation import (
    project_scope_violation,
    validated_slug,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.job import Job
from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobStatus
from infrastructure.persistence import concept_revision_ops as revision_ops
from infrastructure.persistence.job_repository import complete_job, poll_job
from infrastructure.persistence.job_transition_ops import start_queued_job
from infrastructure.persistence.replay_store import ReplayRecord, insert_replay, load_replay
from infrastructure.research.manual_research_dto import ResearchResult, SourceRef
from infrastructure.research.manual_research_payload import (
    concept_body,
    now_ms,
    research_result,
    result_digest,
    result_outcome,
    scope_key,
)
from infrastructure.research.manual_research_replay import replayed_revision
from infrastructure.research.manual_research_scope import verify_job_scope
from infrastructure.research.manual_research_validation import invalid

_IMPORT_OPERATION = "research.manual_import"


def import_manual_result(
    connection: sqlite3.Connection,
    project_id: str,
    job_id: str,
    body: str,
    sources: tuple[SourceRef, ...],
    slug: str | None,
    expected_revision: int | None,
) -> ResearchResult:
    """Accept one result or replay the already committed one."""
    scope = scope_key(project_id)
    replay = load_replay(connection, _IMPORT_OPERATION, scope, job_id)
    if replay is not None:
        return _replay(connection, project_id, replay, job_id, body, sources, slug)

    job = poll_job(connection, project_id, job_id)
    if job is None:
        invalid("research job does not exist", check="job")
    verify_job_scope(connection, project_id, job)
    resolved = slug or _slug_from_ref(job.ref_id)
    digest = result_digest(job_id, body, sources, resolved)
    expected = (
        _expected_at_head(connection, project_id, resolved)
        if expected_revision is None
        else expected_revision
    )
    now = now_ms()
    job = _running(connection, project_id, job)
    revision = revision_ops.append_revision(
        connection,
        project_id,
        resolved,
        expected,
        concept_body(body, resolved, sources),
        now,
    )
    completed = complete_job(
        connection,
        project_id,
        job_id,
        JobOutcome.complete(),
        now,
    )
    if completed is None or completed.status is not JobStatus.SUCCEEDED:
        invalid("research job could not be completed", check="job_status")
    insert_replay(
        connection,
        _IMPORT_OPERATION,
        scope,
        job_id,
        digest,
        result_outcome(revision),
        now,
    )
    return research_result(
        project_id,
        job_id,
        completed.status,
        revision,
        body,
        sources,
        reused=False,
    )


def _replay(
    connection: sqlite3.Connection,
    project_id: str,
    replay: ReplayRecord,
    job_id: str,
    body: str,
    sources: tuple[SourceRef, ...],
    slug: str | None,
) -> ResearchResult:
    revision = replayed_revision(connection, project_id, replay)
    job = poll_job(connection, project_id, job_id)
    if job is None or job.status is not JobStatus.SUCCEEDED:
        invalid("research job is not complete", check="job_status")
    digest = result_digest(job_id, body, sources, slug or revision.concept_slug)
    if digest != replay.request_digest:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="research job already accepted a different manual result",
            details={"check": "request_digest", "job_id": job_id},
        )
    return research_result(
        project_id,
        job_id,
        job.status,
        revision,
        body,
        sources,
        reused=True,
    )


def _running(connection: sqlite3.Connection, project_id: str, job: Job) -> Job:
    current: Job | None = job
    if job.status is JobStatus.QUEUED:
        started = start_queued_job(connection, project_id, job.job_id, now_ms())
        current = started if started is not None else poll_job(connection, project_id, job.job_id)
    if current is None or current.status is not JobStatus.RUNNING:
        invalid("research job is not runnable", check="job_status")
    return current


def _expected_at_head(connection: sqlite3.Connection, project_id: str, slug: str) -> int:
    head = revision_ops.current_head(connection, slug)
    if head is None:
        return 0
    stored_project, current = head
    if stored_project != project_id:
        raise project_scope_violation(project_id, stored_project)
    return current


def _slug_from_ref(ref_id: str | None) -> str:
    if ref_id is None:
        invalid("research job has no request id to derive a slug", check="job")
    return validated_slug(ref_id)


__all__ = ["import_manual_result"]
