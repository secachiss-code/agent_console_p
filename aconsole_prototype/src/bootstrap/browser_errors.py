"""The errors the browser runtime returns for requests it refuses."""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

SHUTTING_DOWN = "shutting_down"


def invalid(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message)


def busy(message: str, reason: str, **details: object) -> AconsoleError:
    """The request is fine, the daemon cannot take it now. ``reason`` is for the client."""
    return AconsoleError(ErrorCode.SERVER_BUSY, ErrorCategory.INFRA, message, retryable=True,
                         details={"reason": reason, **details})


def foreign(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INGEST_UNAUTHORIZED, ErrorCategory.SECURITY, message)
