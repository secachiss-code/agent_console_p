"""Return the safe state of one research job for its owning project.

K06 reads one D22 row through a project-scoped :class:`ResearchJobReader`. A
missing id, an id of another project, and an id of another job kind produce the
same not-found refusal, so a caller cannot probe for foreign rows. The reader
is also bound to one project; asking it for a different project refuses before
the lookup.

The returned :class:`ResearchJobView` contains only metadata: status, progress,
stage, the safe outcome, and a bounded error summary. Raw ``result_json`` and
``error_json`` never cross this boundary; they are projected and redacted by
:mod:`poll_research_job_safe`.
"""

from __future__ import annotations

import inspect
from typing import NoReturn, final

from application.use_cases.poll_research_job_dto import (
    ResearchJobView,
    ResearchState,
    SafeErrorSummary,
)
from application.use_cases.poll_research_job_protocol import (
    Principal,
    ResearchJobReader,
)
from application.use_cases.poll_research_job_safe import research_job_view, safe_text
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind


@final
class PollResearchJob:
    """Read one research job without exposing provider secrets."""

    def __init__(self, jobs: ResearchJobReader) -> None:
        self._jobs: ResearchJobReader = jobs

    async def poll(self, principal: Principal, job_id: str) -> ResearchJobView:
        """Return the state of ``job_id`` when it belongs to the principal."""
        project_id = _authorize(principal, self._jobs)
        safe_job_id = _required_id(job_id)
        job = await _read(self._jobs, project_id, safe_job_id)
        if job is None or job.kind is not JobKind.PERPLEXITY_DEEP:
            _not_found()
        if job.project_id not in ("", project_id):
            _not_found()
        return research_job_view(job, project_id)

    async def execute(self, principal: Principal, job_id: str) -> ResearchJobView:
        """Command-style alias for callers that use ``execute``."""
        return await self.poll(principal, job_id)


async def poll(
    principal: Principal,
    job_id: str,
    *,
    jobs: ResearchJobReader,
) -> ResearchJobView:
    """Module-level form of :meth:`PollResearchJob.poll`."""
    return await PollResearchJob(jobs).poll(principal, job_id)


async def _read(
    jobs: ResearchJobReader,
    project_id: str,
    job_id: str,
) -> Job | None:
    """Call a sync or async reader and return only a typed D22 row."""
    try:
        result = jobs.read_for_project(project_id, job_id)
        if inspect.isawaitable(result):
            result = await result
    except AconsoleError:
        raise
    except Exception as error:
        raise _read_failed(error) from None
    return _as_job(result)


def _as_job(value: object) -> Job | None:
    if value is None or isinstance(value, Job):
        return value
    raise _read_failed(TypeError("research job reader returned an unknown value"))


def _authorize(principal: Principal, jobs: ResearchJobReader) -> str:
    raw = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("principal must name a confirmed project", check="project")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", None)
    if access is not None and project_id not in access:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot read research for project {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    scoped = getattr(jobs, "project_id", "")
    if isinstance(scoped, str) and scoped and scoped != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"research reader for project {scoped} cannot serve {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    return project_id


def _required_id(job_id: object) -> str:
    if not isinstance(job_id, str) or not job_id or "\x00" in job_id:
        _invalid("job_id must be a non-empty string", check="job_id")
    return job_id


def _not_found() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="research job is not available in this project",
        details={"check": "job"},
    )


def _read_failed(error: Exception) -> AconsoleError:
    reason = safe_text(str(error))
    details = {"check": "job_read", "reason": reason or "unreadable"}
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="research job state could not be read",
        hint="Retry the poll or repair the async_jobs row",
        details=details,
    )


def _invalid(message: str, *, check: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = [
    "Job",
    "PollResearchJob",
    "Principal",
    "ResearchJobReader",
    "ResearchJobView",
    "ResearchState",
    "SafeErrorSummary",
    "poll",
]
