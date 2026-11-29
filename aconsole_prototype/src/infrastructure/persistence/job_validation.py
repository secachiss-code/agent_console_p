"""Argument validation for the D22 job repository."""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobKind, JobOutcomeKind


def coerce_job_kind(kind: JobKind | str) -> JobKind:
    try:
        return JobKind(kind)
    except TypeError, ValueError:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"Unsupported job kind: {kind!r}",
        ) from None


def coerce_outcome(outcome: JobOutcome | JobOutcomeKind | str) -> JobOutcome:
    if isinstance(outcome, JobOutcome):
        return outcome
    if isinstance(outcome, JobOutcomeKind):
        return JobOutcome(outcome)
    parsed = JobOutcome.from_json(outcome)
    if parsed is not None:
        return parsed
    try:
        return JobOutcome(JobOutcomeKind(outcome))
    except ValueError:
        pass
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"Unsupported job outcome: {outcome!r}",
    )


def required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"job {field} must be a non-empty string",
        )
    return value


def required_now(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="job now_ms must be a non-negative integer",
        )
    return value


def required_progress(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="job progress_pct must be an integer between 0 and 100",
        )
    return value


__all__ = [
    "coerce_job_kind",
    "coerce_outcome",
    "required_now",
    "required_progress",
    "required_text",
]
