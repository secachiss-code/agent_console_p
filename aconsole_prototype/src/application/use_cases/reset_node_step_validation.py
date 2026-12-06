"""Request validation for the H21 reset command."""

from __future__ import annotations

from application.use_cases.begin_node_step_protocol import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import L2StepCursor

StepCursor = L2StepCursor


def validated_attempt_id(value: object) -> str:
    """Return a non-empty attempt id without NUL bytes."""
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid("attempt_id must be a non-empty string", check="attempt_id")
    return value


def validated_cursor(value: object) -> L2StepCursor:
    """Return one of the four L2 cursors."""
    if isinstance(value, L2StepCursor):
        return value
    if isinstance(value, str):
        try:
            return L2StepCursor(value)
        except ValueError:
            pass
    raise invalid(
        "cursor must be one of spec, patch, test, verify",
        check="cursor",
    )


def validated_fence(value: object) -> int:
    """Return a non-negative integer fence."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise invalid("fence must be a non-negative integer", check="fence")
    return value


def authorize_project(principal: Principal, project_id: str) -> None:
    """Refuse a principal scoped to another project."""
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot reset a step in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def invalid(message: str, **details: object) -> AconsoleError:
    """Build the canonical request-validation refusal."""
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "StepCursor",
    "authorize_project",
    "invalid",
    "validated_attempt_id",
    "validated_cursor",
    "validated_fence",
]
