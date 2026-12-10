"""The validation error the browser runtime returns for bad requests."""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def invalid(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message)
