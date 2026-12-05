"""Input and project-scope checks for the H08 boot recovery."""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def validated_project_id(project_id: object) -> str:
    """Return a non-empty project id without NUL bytes."""
    if not isinstance(project_id, str) or not project_id or "\x00" in project_id:
        raise _invalid("project_id must be a non-empty string", check="project_id")
    return project_id


def validated_boot_id(boot_id: object) -> str:
    """Return a non-empty boot identity without NUL bytes."""
    if not isinstance(boot_id, str) or not boot_id or "\x00" in boot_id:
        raise _invalid("boot_id must be a non-empty string", check="boot_id")
    return boot_id


def authorize_project(project_id: str, scoped_project_id: str) -> None:
    """Refuse a project other than the one this unit of work may write."""
    if project_id != scoped_project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot recover attempts in project {scoped_project_id}",
            details={
                "check": "project",
                "project_id": scoped_project_id,
                "received": project_id,
            },
        )


def _invalid(message: str, *, check: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = [
    "authorize_project",
    "validated_boot_id",
    "validated_project_id",
]
