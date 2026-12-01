"""Validation helpers for the K04 research submission boundary.

The caller project must match the writer project and, when the principal
exposes a verified ``project_ids`` set, belong to that set. Every field and
explicit secret value is checked before K03 sees it. Refusals are typed and
never include the rejected text or a secret value.
"""

from __future__ import annotations

from typing import NoReturn

from application.use_cases.submit_research_dto import ResearchRequest
from application.use_cases.submit_research_protocol import Principal, ResearchJobUnitOfWork
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def authorize(principal: Principal, jobs: ResearchJobUnitOfWork) -> str:
    """Return the confirmed project id or raise a scoped refusal."""
    raw = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        invalid("principal must name a confirmed project", check="project")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", None)
    if access is not None and project_id not in access:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot submit research for project {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    scoped = getattr(jobs, "project_id", "")
    if isinstance(scoped, str) and scoped and scoped != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"research writer for project {scoped} cannot serve {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    return project_id


def validated_request(request: object) -> ResearchRequest:
    """Return a typed request or raise without echoing its content."""
    if not isinstance(request, ResearchRequest):
        invalid("request must be a ResearchRequest", check="request")
    fields = request.fields
    if not fields or not any(field.strip() for field in fields):
        invalid("research request requires a non-empty field", check="fields")
    for field in fields:
        if "\x00" in field:
            invalid("research fields must be text without NUL", check="fields")
    for secret in request.explicit_secret_values:
        if "\x00" in secret:
            invalid("secret values must be text without NUL", check="secrets")
    _ = required_id(request.mode, "mode")
    _ = required_id(request.focus, "focus")
    return request


def required_id(value: object, field: str) -> str:
    """Return a non-empty identifier or raise a typed validation error."""
    if not isinstance(value, str) or not value or "\x00" in value:
        invalid(f"{field} must be a non-empty string", check=field)
    return value


def invalid(message: str, *, check: str) -> NoReturn:
    """Raise the stable validation error used by K04 inputs."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = ["authorize", "invalid", "required_id", "validated_request"]
