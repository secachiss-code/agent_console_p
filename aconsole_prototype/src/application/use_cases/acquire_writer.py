"""Acquire the single writer of an existing work session.

``AcquireWriter`` is the application boundary for H11. It checks the
authenticated project and tab before any writer call. The scoped unit of work
loads the session, lets :meth:`WorkSession.acquire_writer` decide between an
idempotent repeat, a fresh acquire, and the canonical ``WORKTREE_BUSY``
rejection, then persists the owner with a guarded update keyed by the owner
that was read. The returned :class:`WriterState` is the owner committed by that
update.

A tab that already owns the worktree is returned unchanged: the repeat neither
adds a row nor moves ``updated_at_epoch_ms``.
"""

from __future__ import annotations

from typing import final

from application.use_cases.acquire_writer_protocol import (
    AcquireWriterUnitOfWork,
    Principal,
    WriterState,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class AcquireWriter:
    """Validate one acquire request, then let the scoped writer commit it."""

    def __init__(self, uow: AcquireWriterUnitOfWork) -> None:
        self._uow: AcquireWriterUnitOfWork = uow

    async def execute(
        self,
        principal: Principal,
        session_id: str,
        tab_id: str,
    ) -> WriterState:
        """Acquire ``session_id`` for the principal tab and return the owner."""
        safe_session_id = _required_id(session_id, "session_id")
        safe_tab_id = _required_id(tab_id, "tab_id")
        _authorize_project(principal, self._uow.project_id)
        _authorize_tab(principal, safe_tab_id)
        return await self._uow.acquire(safe_session_id, safe_tab_id)


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot acquire a writer in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _authorize_tab(principal: Principal, tab_id: str) -> None:
    authenticated = getattr(principal, "tab_id", None)
    if authenticated != tab_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_TAB_MISMATCH,
            category=ErrorCategory.SECURITY,
            message=f"tab '{tab_id}' does not match the authenticated tab",
            details={"check": "tab", "authenticated_tab_id": authenticated},
        )


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "AcquireWriter",
    "AcquireWriterUnitOfWork",
    "Principal",
    "WriterState",
]
