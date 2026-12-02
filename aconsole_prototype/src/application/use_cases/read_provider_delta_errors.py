"""Stable refusals for the K09 provider delta boundary.

All messages are fixed and contain only identifiers or check names. A reader
error never echoes transcript text, and a stale or concurrent ACK is typed so
the caller can distinguish it from an authentication failure.
"""

from __future__ import annotations

from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def invalid(message: str, *, check: str) -> NoReturn:
    """Raise a stable input refusal."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


def stale_cursor() -> NoReturn:
    """Refuse an ACK that would move a cursor backwards."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="provider cursor must move forward",
        details={"check": "cursor", "reason": "stale"},
    )


def cursor_conflict() -> NoReturn:
    """Refuse a concurrent ACK that lost the compare-and-set."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="provider cursor changed during acknowledgement",
        retryable=True,
        hint="Re-read the delta and acknowledge the new proposed cursor",
        details={"check": "cursor", "reason": "concurrent"},
    )


def unauthorized(message: str, *, check: str, project_id: str) -> NoReturn:
    """Raise a scoped security refusal without echoing message content."""
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=message,
        details={"check": check, "project_id": project_id},
    )


def read_failed(message: str) -> NoReturn:
    """Raise a typed infrastructure failure for a broken reader or store."""
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message=message,
        hint="Retry the read or repair the provider cursor store",
        details={"check": "provider_delta"},
    )


__all__ = [
    "cursor_conflict",
    "invalid",
    "read_failed",
    "stale_cursor",
    "unauthorized",
]
