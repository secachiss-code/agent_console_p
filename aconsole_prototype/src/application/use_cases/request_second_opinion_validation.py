"""Validation and fixed refusals for the K10 review job."""

from __future__ import annotations

from collections.abc import Collection
from typing import NoReturn

from application.use_cases.request_second_opinion_protocol import (
    DiffSource,
    ReviewJobStore,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_MISSING = object()


def authorize(
    principal: object,
    jobs: ReviewJobStore,
    diffs: DiffSource,
) -> str:
    """Return the confirmed project or raise a typed security refusal."""
    raw = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        invalid("principal must name a confirmed project", check="project")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", _MISSING)
    if access is not _MISSING:
        allowed = isinstance(access, Collection) and project_id in access
        if not allowed:
            _unauthorized(project_id, "principal access")
    for name, dependency in (("job store", jobs), ("diff source", diffs)):
        scoped = getattr(dependency, "project_id", "")
        if isinstance(scoped, str) and scoped and scoped != project_id:
            _unauthorized(project_id, f"{name} for project {scoped}")
    return project_id


def required_text(value: object, field: str) -> str:
    """Return one non-empty identifier without trimming its content."""
    if not isinstance(value, str) or not value or "\x00" in value:
        invalid(f"{field} must be a non-empty string", check=field)
    return value


def redaction_failed(error: ValueError) -> NoReturn:
    """Translate a K03 budget/redaction refusal into a safe use-case error."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="review diff cannot be redacted safely",
        hint="Reduce the diff or remove unsupported secret encodings",
        details={"check": "redaction"},
    ) from error


def requirement(condition: bool, message: str, *, check: str) -> None:
    """Raise ``INVALID_PARAMS`` when a validated invariant is false."""
    if not condition:
        invalid(message, check=check)


def invalid(message: str, *, check: str) -> NoReturn:
    """Raise the stable validation error used by every K10 refusal."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


def _unauthorized(project_id: str, detail: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=f"principal cannot create a review job for project {project_id}",
        details={"check": "project", "project_id": project_id, "detail": detail},
    )


__all__ = [
    "authorize",
    "invalid",
    "redaction_failed",
    "requirement",
    "required_text",
]
