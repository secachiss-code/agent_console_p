"""Validation helpers for the H06 manual accepted recovery."""

from __future__ import annotations

from application.use_cases.recover_node_protocol import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole

_HEX = frozenset("0123456789abcdef")


def validated_node_id(value: object) -> str:
    """Return a non-empty node id without NUL bytes."""
    return _required_text(value, "node_id")


def validated_commit_oid(value: object) -> str:
    """Return an exact lowercase 40- or 64-character commit OID."""
    if not isinstance(value, str) or len(value) not in {40, 64}:
        raise _invalid(
            "commit_oid must be an exact 40- or 64-character commit OID",
            check="commit_oid",
        )
    if any(char not in _HEX for char in value):
        raise _invalid(
            "commit_oid must be a lowercase hexadecimal commit OID",
            check="commit_oid",
        )
    return value


def validated_report_ref(value: object) -> str:
    """Return a non-empty external evidence reference without NUL bytes."""
    report_ref = _required_text(value, "report_ref")
    if not report_ref.strip():
        raise _invalid("report_ref must contain external evidence", check="report_ref")
    return report_ref


def authorize_project(principal: Principal, project_id: str) -> None:
    """Refuse a principal that is not narrowed to this project."""
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot recover a node in project {project_id}",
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
            message="node recovery requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can accept a commit",
            details={"check": "actor", "actor": actor.value},
        )
    return actor


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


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
    "validated_commit_oid",
    "validated_node_id",
    "validated_report_ref",
]
