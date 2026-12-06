"""Request validation for the H22 blocked-work escalation."""

from __future__ import annotations

from application.use_cases.escalate_node_protocol import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import EscalationReason


def validated_node_id(value: object) -> str:
    """Return a non-empty node id without NUL bytes."""
    return _required_text(value, "node_id")


def validated_attempt_id(value: object) -> str:
    """Return a non-empty attempt id without NUL bytes."""
    return _required_text(value, "attempt_id")


def validated_reason(value: object) -> EscalationReason | str:
    """Return a canonical reason or a non-empty free-form operator message."""
    if isinstance(value, EscalationReason):
        return value
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(
            "reason must be an EscalationReason or a non-empty string",
            check="reason",
        )
    try:
        return EscalationReason(value)
    except ValueError:
        pass
    try:
        return EscalationReason(value.casefold())
    except ValueError:
        return value


def authorize_project(principal: Principal, project_id: str) -> None:
    """Refuse a principal that is not narrowed to this project."""
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot escalate a node in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(f"{field} must be a non-empty string", check=field)
    return value


def invalid(message: str, **details: object) -> AconsoleError:
    """Build the canonical request-validation refusal."""
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "authorize_project",
    "invalid",
    "validated_attempt_id",
    "validated_node_id",
    "validated_reason",
]
