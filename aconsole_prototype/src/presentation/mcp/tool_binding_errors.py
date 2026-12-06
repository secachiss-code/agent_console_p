"""Typed refusals raised by the MCP tool bindings."""

from __future__ import annotations

from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def unauthorized(project_id: object) -> NoReturn:
    """Refuse a principal or handler bound to another project."""
    reject(
        ErrorCode.INGEST_UNAUTHORIZED,
        ErrorCategory.SECURITY,
        f"principal cannot use commands for project {project_id}",
        "Use the confirmed project for this session",
        "project",
        project_id=str(project_id),
    )


def invalid(name: str, message: str) -> NoReturn:
    """Refuse arguments that do not match the advertised tool schema."""
    reject(
        ErrorCode.INVALID_PARAMS,
        ErrorCategory.VALIDATION,
        f"MCP tool '{name}': {message}",
        "Send the arguments advertised for this tool",
        "arguments",
    )


def reject(
    code: ErrorCode,
    category: ErrorCategory,
    message: str,
    hint: str,
    check: str,
    *,
    project_id: str | None = None,
) -> NoReturn:
    """Raise one stable Aconsole error with its failing check."""
    details: dict[str, object] = {"check": check}
    if project_id is not None:
        details["project_id"] = project_id
    raise AconsoleError(
        code=code,
        category=category,
        message=message,
        hint=hint,
        details=details,
    )


__all__ = ["invalid", "reject", "unauthorized"]
