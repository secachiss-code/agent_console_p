"""Validate PTY command fields and authorize session, project, and writer.

The PTY bindings call these checks before they touch the terminal service. A
malformed UUID or geometry is a validation error; a PTY of another session is
a scope violation; a foreign project is unauthorized; and a tab that is not
the current writer is busy.
"""

from __future__ import annotations

from typing import NoReturn
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.pty_command_protocol import TerminalOwner, TerminalService

MAX_GEOMETRY = 0xFFFF


def as_params[T](params: object, expected: type[T]) -> T:
    """Require the DTO the router already decoded for this method."""
    if not isinstance(params, expected):
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"params must be {expected.__name__}",
            details={"check": "params"},
        )
    return params


def session_id(value: object) -> str:
    """Return one non-empty session id."""
    if not isinstance(value, str) or not value or "\x00" in value:
        invalid("session_id must be a non-empty string", check="session_id")
    return value


def pty_id(value: object) -> UUID:
    """Parse one non-nil PTY UUID before any directory lookup."""
    if not isinstance(value, str):
        invalid("pty_id must be a valid UUID", check="pty_id")
    try:
        parsed = UUID(value)
    except ValueError:
        invalid("pty_id must be a valid UUID", check="pty_id", pty_id=value)
    if parsed.int == 0:
        invalid("pty_id must not be the nil UUID", check="pty_id", pty_id=str(parsed))
    return parsed


def geometry(cols: object, rows: object) -> tuple[int, int]:
    """Return a terminal size that fits the 16-bit winsize fields."""
    if not isinstance(cols, int) or isinstance(cols, bool):
        invalid("cols must be an integer", check="geometry", cols=cols, rows=rows)
    if not isinstance(rows, int) or isinstance(rows, bool):
        invalid("rows must be an integer", check="geometry", cols=cols, rows=rows)
    if not 1 <= cols <= MAX_GEOMETRY or not 1 <= rows <= MAX_GEOMETRY:
        invalid(
            "cols and rows must be between 1 and 65535",
            check="geometry",
            cols=cols,
            rows=rows,
        )
    return cols, rows


def session_owner(service: TerminalService, value: str) -> TerminalOwner:
    """Resolve a session before create or an idempotent stop."""
    owner = service.owner_of_session(value)
    if owner is None:
        invalid(
            f"session '{value}' has no terminal",
            check="session_id",
            session_id=value,
        )
    return owner


def pty_owner(service: TerminalService, value: UUID) -> TerminalOwner:
    """Resolve a live PTY before resize or subscribe."""
    owner = service.owner_of(value)
    if owner is None:
        invalid(f"PTY '{value}' is unknown", check="pty_id", pty_id=str(value))
    return owner


def require_same_session(owner: TerminalOwner, value: str, terminal: UUID) -> None:
    """Reject a PTY whose directory entry names another session."""
    if owner.session_id == value:
        return
    raise AconsoleError(
        code=ErrorCode.SCOPE_VIOLATION,
        category=ErrorCategory.SECURITY,
        message=f"PTY '{terminal}' does not belong to session '{value}'",
        hint="Use the session that owns this PTY",
        details={"check": "session", "session_id": value, "pty_id": str(terminal)},
    )


def require_project(principal: Principal, owner: TerminalOwner) -> None:
    """Reject a terminal from another project before any output or mutation."""
    if owner.project_id == principal.project_id:
        return
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=f"principal cannot use a terminal of project {owner.project_id}",
        details={"check": "project", "project_id": owner.project_id},
    )


def require_writer(principal: Principal, owner: TerminalOwner) -> None:
    """Require the authenticated tab to be the terminal's current writer."""
    require_project(principal, owner)
    tab_id = owner.writer_tab_id
    if tab_id is not None and principal.tab_id == tab_id:
        return
    raise AconsoleError(
        code=ErrorCode.WORKTREE_BUSY,
        category=ErrorCategory.DOMAIN,
        message=f"terminal is owned by tab '{tab_id}'",
        hint="Acquire the writer or hand it off before changing the PTY",
        details={"check": "writer", "owner_tab_id": tab_id},
    )


def invalid(message: str, **details: object) -> NoReturn:
    """Raise one stable invalid-params error with the failing field."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        hint="Send a valid session, UUID, and terminal geometry",
        details=details,
    )


__all__ = [
    "as_params",
    "geometry",
    "invalid",
    "pty_id",
    "pty_owner",
    "require_project",
    "require_same_session",
    "require_writer",
    "session_id",
    "session_owner",
]
