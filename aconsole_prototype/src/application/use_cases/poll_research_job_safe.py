"""Build the safe K06 projection from one D22 research job.

Only allow-listed metadata leaves this module. The typed outcome is rebuilt
from its three fields, and a stored failure is parsed as JSON and reduced to a
bounded code/message summary. Every string is redacted with K03's rules before
it is returned, so a provider exception that embeds a credential cannot leak
through the poll response.
"""

from __future__ import annotations

from application.use_cases.poll_research_job_dto import (
    ResearchJobView,
    ResearchState,
    SafeErrorSummary,
)
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.entities.job import Job
from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobOutcomeKind, JobStatus
from infrastructure.research.secret_redactor import redact_export

_MAX_TEXT_CHARS = 2_048
_MAX_PARSE_CHARS = 65_536
_ERROR_CODE_KEYS = ("code", "reason_code", "kind", "type")
_ERROR_MESSAGE_KEYS = ("message", "detail", "error", "exception", "summary")


def research_job_view(job: Job, project_id: str = "") -> ResearchJobView:
    """Project one row without its raw result or error payload."""
    outcome = safe_outcome(job.outcome) if job.terminal else None
    return ResearchJobView(
        job_id=job.job_id,
        project_id=job.project_id or project_id,
        request_id=job.ref_id,
        kind=job.kind,
        status=job.status,
        state=_state(job.status),
        progress_pct=job.progress_pct,
        stage_label=safe_text(job.stage_label),
        outcome=outcome,
        error=_safe_error(job, outcome),
        created_at_epoch_ms=job.created_at_epoch_ms,
        updated_at_epoch_ms=job.updated_at_epoch_ms,
    )


def _state(status: JobStatus) -> ResearchState:
    if status is JobStatus.QUEUED:
        return ResearchState.QUEUED
    if status is JobStatus.RUNNING:
        return ResearchState.RUNNING
    return ResearchState.TERMINAL


def safe_outcome(outcome: JobOutcome | None) -> JobOutcome | None:
    """Return only the typed, redacted fields of a stored outcome."""
    if outcome is None:
        return None
    return JobOutcome(
        kind=outcome.kind,
        reason_code=safe_optional(outcome.reason_code),
        message=safe_optional(outcome.message),
    )


def _safe_error(job: Job, outcome: JobOutcome | None) -> SafeErrorSummary | None:
    """Build a failure summary only when the row itself is failed."""
    if job.status is not JobStatus.FAILED:
        return None
    stored = _parse_error(job.error_json)
    if stored is not None:
        return stored
    if outcome is not None and outcome.kind in {
        JobOutcomeKind.ACTION_REQUIRED,
        JobOutcomeKind.RETRYABLE_FAILURE,
    }:
        return SafeErrorSummary(
            code=safe_text(outcome.reason_code or outcome.kind.value),
            message=safe_optional(outcome.message),
            retryable=outcome.kind is JobOutcomeKind.RETRYABLE_FAILURE,
        )
    return SafeErrorSummary(code="job_failed")


def _parse_error(text: str | None) -> SafeErrorSummary | None:
    if text is None:
        return None
    if len(text) > _MAX_PARSE_CHARS:
        return SafeErrorSummary(code="job_error")
    try:
        raw: JsonValue = JsonTextParser(text).parse()
    except AconsoleError:
        return SafeErrorSummary(code="job_error", message=safe_optional(text))
    if isinstance(raw, str):
        return SafeErrorSummary(code="job_error", message=safe_optional(raw))
    if not isinstance(raw, dict):
        return SafeErrorSummary(code="job_error")
    code = _first_text(raw, _ERROR_CODE_KEYS) or "job_error"
    message = _first_text(raw, _ERROR_MESSAGE_KEYS)
    return SafeErrorSummary(
        code=safe_text(code),
        message=safe_optional(message),
        retryable=raw.get("retryable") is True,
    )


def _first_text(payload: dict[str, JsonValue], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def safe_optional(text: str | None) -> str | None:
    """Redact and bound an optional diagnostic string."""
    if not text:
        return None
    return safe_text(text)


def safe_text(text: str | None) -> str:
    """Redact K03 token forms, then bound the returned diagnostic text."""
    if not text:
        return ""
    if len(text) > _MAX_PARSE_CHARS:
        return "[REDACTED]"
    try:
        clean = redact_export((text,), ()).fields[0]
    except ValueError:
        return "[REDACTED]"
    return clean[:_MAX_TEXT_CHARS]


__all__ = [
    "research_job_view",
    "safe_optional",
    "safe_outcome",
    "safe_text",
]
