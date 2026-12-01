"""Create exactly one queued research job per request id and digest.

``SubmitResearch`` is the application boundary for K04. It validates the
confirmed project and the request id, applies K03 to every exportable field,
and builds a canonical digest from the redacted result only. The writer port
atomically stores that digest in ``operation_replays`` and inserts one queued
``async_jobs`` row. A repeat with the same digest returns the stored job; a
different digest under the same request id is refused before a second row is
written.

The worker is started only after the writer commit and only when this call
created the job. The task carries ``RedactedRequest``, so neither the provider
nor a diagnostic sink can receive the original fixture secret.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import final

from application.use_cases.submit_research_dto import (
    JobRef,
    RedactedRequest,
    ResearchRequest,
    ResearchTask,
    SubmissionDiagnostics,
)
from application.use_cases.submit_research_protocol import (
    DiagnosticsSink,
    Principal,
    ResearchJobUnitOfWork,
    ResearchWorker,
)
from application.use_cases.submit_research_validation import (
    authorize,
    invalid,
    required_id,
    validated_request,
)
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.research.secret_redactor import RedactedExport, redact_export

_DIGEST_VERSION = "research.submit.v1"
type Redactor = Callable[[tuple[str, ...], tuple[str, ...]], RedactedExport]


@final
class SubmitResearch:
    """Redact one request, then create or replay its queued job."""

    def __init__(
        self,
        jobs: ResearchJobUnitOfWork,
        *,
        worker: ResearchWorker | None = None,
        diagnostics: DiagnosticsSink | None = None,
        redactor: Redactor = redact_export,
    ) -> None:
        self._jobs: ResearchJobUnitOfWork = jobs
        self._worker: ResearchWorker | None = worker
        self._diagnostics: DiagnosticsSink | None = diagnostics
        self._redactor: Redactor = redactor

    async def submit(
        self,
        principal: Principal,
        request_id: str,
        request: ResearchRequest,
    ) -> JobRef:
        """Return the one job for ``request_id`` and its canonical digest."""
        project_id = authorize(principal, self._jobs)
        safe_request_id = required_id(request_id, "request_id")
        safe_request = validated_request(request)
        redacted = self._redact(safe_request)
        digest = request_digest(redacted)
        ref = await self._jobs.create_once(project_id, safe_request_id, digest)
        if ref.created and self._worker is not None:
            task = ResearchTask(
                job_id=ref.job_id,
                project_id=ref.project_id,
                request_id=ref.request_id,
                request=redacted,
            )
            await self._worker.enqueue(task)
        if self._diagnostics is not None:
            self._diagnostics.record(_diagnostics(ref, redacted))
        return ref

    async def execute(
        self,
        principal: Principal,
        request_id: str,
        request: ResearchRequest,
    ) -> JobRef:
        """Command-style alias for callers that use ``execute``."""
        return await self.submit(principal, request_id, request)

    def _redact(self, request: ResearchRequest) -> RedactedRequest:
        try:
            safe = self._redactor(request.fields, request.explicit_secret_values)
        except ValueError as error:
            raise invalid(
                "research export cannot be redacted safely",
                check="redaction",
            ) from error
        return RedactedRequest(
            fields=safe.fields,
            mode=request.mode,
            focus=request.focus,
            replacements=safe.replacements,
        )


def request_digest(request: RedactedRequest) -> str:
    """Hash the redacted request as deterministic JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "fields": list(request.fields),
        "focus": request.focus,
        "mode": request.mode,
        "version": _DIGEST_VERSION,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def submit(
    principal: Principal,
    request_id: str,
    request: ResearchRequest,
    *,
    jobs: ResearchJobUnitOfWork,
    worker: ResearchWorker | None = None,
    diagnostics: DiagnosticsSink | None = None,
    redactor: Redactor = redact_export,
) -> JobRef:
    """Module-level form of :meth:`SubmitResearch.submit`."""
    use_case = SubmitResearch(
        jobs,
        worker=worker,
        diagnostics=diagnostics,
        redactor=redactor,
    )
    return await use_case.submit(principal, request_id, request)


def _diagnostics(ref: JobRef, request: RedactedRequest) -> SubmissionDiagnostics:
    return SubmissionDiagnostics(
        job_id=ref.job_id,
        project_id=ref.project_id,
        request_id=ref.request_id,
        replacements=request.replacements,
        field_count=len(request.fields),
        byte_count=request.byte_count,
    )


__all__ = [
    "DiagnosticsSink",
    "JobRef",
    "Principal",
    "RedactedRequest",
    "ResearchJobUnitOfWork",
    "ResearchRequest",
    "ResearchTask",
    "ResearchWorker",
    "SubmissionDiagnostics",
    "SubmitResearch",
    "request_digest",
    "submit",
]
