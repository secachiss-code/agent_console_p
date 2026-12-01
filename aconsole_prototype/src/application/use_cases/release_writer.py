"""Release the single writer of an existing work session by its own name.

``ReleaseWriter`` is the application boundary for H12. It checks the
authenticated project and tab before any writer call, so the caller tab comes
from the principal context rather than only from the payload. The scoped unit
of work loads the session, lets :meth:`WorkSession.release_writer` decide
whether this tab still owns the worktree, and persists the cleared owner with a
guarded update keyed by the owner that was read.

A tab that no longer owns the worktree is a no-op: a late release after a
handoff leaves the new owner in place and does not move ``updated_at_epoch_ms``.
The returned :class:`WriterState` is the owner committed by that update.
"""

from __future__ import annotations

from typing import Protocol, final

from application.use_cases.acquire_writer_protocol import Principal, WriterState
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


class ReleaseWriterUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def release(self, session_id: str, tab_id: str) -> WriterState:
        """Load the session, release its writer, and persist the owner."""
        ...


@final
class ReleaseWriter:
    """Validate one release request, then let the scoped writer commit it."""

    def __init__(self, uow: ReleaseWriterUnitOfWork) -> None:
        self._uow: ReleaseWriterUnitOfWork = uow

    async def execute(
        self,
        principal: Principal,
        session_id: str,
        tab_id: str,
    ) -> WriterState:
        """Release ``session_id`` for the principal tab and return the owner."""
        safe_session_id = _required_id(session_id, "session_id")
        safe_tab_id = _required_id(tab_id, "tab_id")
        _authorize_project(principal, self._uow.project_id)
        _authorize_tab(principal, safe_tab_id)
        return await self._uow.release(safe_session_id, safe_tab_id)


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot release a writer in project {project_id}",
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
    "Principal",
    "ReleaseWriter",
    "ReleaseWriterUnitOfWork",
    "WriterState",
]
