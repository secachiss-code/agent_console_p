"""Failures of extension operations, worded for the person who reads the card."""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def refused(message: str, hint: str = "") -> AconsoleError:
    return AconsoleError(ErrorCode.POLICY_UNSUPPORTED, ErrorCategory.VALIDATION, message,
                         hint=hint)
