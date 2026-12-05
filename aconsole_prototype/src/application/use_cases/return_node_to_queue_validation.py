"""Validation helpers for the H17 return-to-queue command."""

from __future__ import annotations

from application.use_cases.return_node_to_queue_protocol import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole


def validated_node_id(value: object) -> str:
    """Return a non-empty node id without NUL bytes."""
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid("node_id must be a non-empty string", check="node_id")
    return value


def validated_expected_version(value: object) -> int:
    """Return a non-negative optimistic-lock version."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(
            "expected_version must be a non-negative integer",
            check="expected_version",
        )
    return value


def authorize_project(principal: Principal, project_id: str) -> None:
    """Refuse a principal that is not narrowed to this project."""
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot return a node in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def confirmed_human(principal: Principal) -> ActorRole:
    """Return the confirmed HUMAN role or raise a typed refusal."""
    raw: object = getattr(principal, "actor", None)
    try:
        actor = ActorRole(raw)
    except TypeError, ValueError:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="return to queue requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can return a node to the queue",
            details={"check": "actor", "actor": actor.value},
        )
    return actor


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "authorize_project",
    "confirmed_human",
    "validated_expected_version",
    "validated_node_id",
]
