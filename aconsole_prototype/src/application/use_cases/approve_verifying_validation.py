"""Validation helpers for the H19 verification approval command."""

from __future__ import annotations

from application.use_cases.approve_verifying_protocol import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole

_HEX = frozenset("0123456789abcdef")
_HASH_LENGTH = 64


def validated_node_id(value: object) -> str:
    """Return a non-empty node id without NUL bytes."""
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid("node_id must be a non-empty string", check="node_id")
    return value


def validated_receipt_id(value: object) -> str:
    """Return a non-empty receipt id without NUL bytes."""
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid("receipt_id must be a non-empty string", check="receipt_id")
    return value


def validated_expected_hash(value: object) -> str:
    """Return the exact lowercase SHA-256 state hash the operator expects."""
    if (
        not isinstance(value, str)
        or len(value) != _HASH_LENGTH
        or any(char not in _HEX for char in value)
    ):
        raise _invalid(
            "expected_hash must be a 64-character lowercase hexadecimal digest",
            check="expected_hash",
        )
    return value


def authorize_project(principal: Principal, project_id: str) -> None:
    """Refuse a principal that is not narrowed to this project."""
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot approve a node in project {project_id}",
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
            message="verification approval requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can approve a VERIFYING node",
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
    "validated_expected_hash",
    "validated_node_id",
    "validated_receipt_id",
]
