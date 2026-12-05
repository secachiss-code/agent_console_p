"""Typed refusals shared by the H25 gate-verdict writer."""

from __future__ import annotations

from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def missing(kind: str, identifier: str, check: str) -> NoReturn:
    """Refuse an absent scoped row without leaking another project's data."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"{kind} '{identifier}' was not found in this project",
        details={"check": check, check: identifier},
    )


def receipt_scope(receipt_id: str, project_id: str) -> NoReturn:
    """Refuse a receipt from another project or job."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"Gate receipt '{receipt_id}' is not in this project or job",
        details={
            "check": "receipt_scope",
            "receipt_id": receipt_id,
            "project_id": project_id,
        },
    )


def gate_failure(check: str, message: str, **details: object) -> NoReturn:
    """Refuse a receipt that does not prove the offered verdict."""
    raise AconsoleError(
        code=ErrorCode.GATE_VERIFICATION_FAILED,
        category=ErrorCategory.DOMAIN,
        message=message,
        hint="Apply only the passing receipt issued for this job, tree, and attempt",
        details={"check": check, **details},
    )


def malformed_receipt(field: str) -> NoReturn:
    """Refuse a receipt object with a missing or mistyped field."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"gate receipt field '{field}' is not valid",
        details={"check": "receipt", "field": field},
    )


def replay_conflict(receipt_id: str) -> NoReturn:
    """Refuse a different payload under an already committed receipt id."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"receipt '{receipt_id}' was already used with a different payload",
        hint="Resend the receipt issued for this job, fence, and verified OID",
        details={"check": "request_digest", "receipt_id": receipt_id},
    )


__all__ = [
    "gate_failure",
    "malformed_receipt",
    "missing",
    "receipt_scope",
    "replay_conflict",
]
