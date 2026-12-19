"""Create one isolated review job for a redacted project diff (K10).

The use case reads only a diff owned by the confirmed project, applies the
K03 redactor to the final text, and passes that safe text to the review job
store as a ``review_diff`` row. When a K08-shaped provider is supplied, the
new job is moved to running, the provider receives a ``RedactedRequest`` with
the safe diff, and the terminal outcome plus answer are stored as read-only
job result data. No Git command, index update, ref update, or file write is
performed, so ``git status`` and every OID stay unchanged.
"""

from __future__ import annotations

import asyncio
import inspect
import math
from collections.abc import Callable
from time import monotonic
from typing import final

from application.context.secret_redactor import RedactedExport, redact_export
from application.interfaces.outbound.research_provider_dto import ProviderOutcome
from application.use_cases.request_second_opinion_payload import job_ref, review_digest
from application.use_cases.request_second_opinion_protocol import (
    DiffSource,
    Principal,
    ReviewJobStore,
    ReviewProvider,
)
from application.use_cases.request_second_opinion_validation import (
    authorize,
    invalid,
    redaction_failed,
    required_text,
)
from application.use_cases.submit_research_dto import JobRef, RedactedRequest
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus

_DEFAULT_TIMEOUT = 30.0
type Redactor = Callable[[tuple[str, ...], tuple[str, ...]], RedactedExport]
type Clock = Callable[[], float]


@final
class RequestSecondOpinion:
    """Redact one project diff, then create and run its review job."""

    def __init__(
        self,
        jobs: ReviewJobStore,
        diffs: DiffSource,
        *,
        provider: ReviewProvider | None = None,
        redactor: Redactor = redact_export,
        explicit_secrets: tuple[str, ...] = (),
        timeout: float = _DEFAULT_TIMEOUT,
        clock: Clock = monotonic,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive finite number")
        self._jobs: ReviewJobStore = jobs
        self._diffs: DiffSource = diffs
        self._provider: ReviewProvider | None = provider
        self._redactor: Redactor = redactor
        self._explicit_secrets: tuple[str, ...] = tuple(explicit_secrets)
        self._timeout: float = float(timeout)
        self._clock: Clock = clock

    async def submit(
        self,
        principal: Principal,
        request_id: str,
        diff_ref: str,
    ) -> JobRef:
        """Return the one review job for this project request."""
        project_id = authorize(principal, self._jobs, self._diffs)
        safe_request_id = required_text(request_id, "request_id")
        safe_diff_ref = required_text(diff_ref, "diff_ref")
        diff = await self._read_diff(project_id, safe_diff_ref)
        if not diff.strip():
            invalid("diff_ref points to an empty diff", check="diff")
        redacted = self._redact(diff)
        ref = await self._jobs.submit(
            project_id,
            safe_request_id,
            JobKind.REVIEW_DIFF.value,
            redacted.text,
        )
        provider = self._provider
        if provider is None:
            return ref
        job = await self._jobs.claim(project_id, ref.job_id)
        if job is None:
            invalid("review job is not available in this project", check="job")
        if job.status is not JobStatus.RUNNING:
            return job_ref(job, ref)
        outcome = await self._run_provider(provider, redacted)
        finished = await self._jobs.finish(project_id, ref.job_id, outcome)
        return job_ref(job if finished is None else finished, ref)

    async def read_review(self, principal: Principal, job_id: str) -> Job | None:
        """Read the stored review data for the owning project."""
        project_id = authorize(principal, self._jobs, self._diffs)
        safe_job_id = required_text(job_id, "job_id")
        return await self._jobs.read(project_id, safe_job_id)

    async def _read_diff(self, project_id: str, diff_ref: str) -> str:
        try:
            raw: object = self._diffs.read(project_id, diff_ref)
            if inspect.isawaitable(raw):
                raw = await raw  # pyright: ignore[reportAny]
        except (ValueError, TypeError) as error:
            raise invalid(
                "diff source returned an unusable value",
                check="diff",
            ) from error
        if not isinstance(raw, str):
            invalid("diff source must return UTF-8 text", check="diff")
        return raw

    def _redact(self, diff: str) -> RedactedRequest:
        try:
            safe = self._redactor((diff,), self._explicit_secrets)
        except ValueError as error:
            redaction_failed(error)
        if len(safe.fields) != 1:
            invalid("redactor must preserve one diff field", check="redaction")
        return RedactedRequest(
            fields=safe.fields,
            mode="review_diff",
            focus="diff",
            replacements=safe.replacements,
        )

    async def _run_provider(
        self,
        provider: ReviewProvider,
        request: RedactedRequest,
    ) -> ProviderOutcome:
        deadline = self._clock() + self._timeout
        try:
            return await provider.run(request, deadline=deadline)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            return ProviderOutcome.retryable_failure(
                "provider_unexpected",
                f"review provider failed: {type(error).__name__}",
            )


async def submit(
    principal: Principal,
    request_id: str,
    diff_ref: str,
    *,
    jobs: ReviewJobStore,
    diffs: DiffSource,
    provider: ReviewProvider | None = None,
    redactor: Redactor = redact_export,
    explicit_secrets: tuple[str, ...] = (),
    timeout: float = _DEFAULT_TIMEOUT,
) -> JobRef:
    """Module-level form of :meth:`RequestSecondOpinion.submit`."""
    use_case = RequestSecondOpinion(
        jobs,
        diffs,
        provider=provider,
        redactor=redactor,
        explicit_secrets=explicit_secrets,
        timeout=timeout,
    )
    return await use_case.submit(principal, request_id, diff_ref)


__all__ = [
    "DiffSource",
    "JobRef",
    "Principal",
    "RedactedRequest",
    "RequestSecondOpinion",
    "ReviewJobStore",
    "ReviewProvider",
    "review_digest",
    "submit",
]
