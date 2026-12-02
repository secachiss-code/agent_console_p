"""Archive a stopped work session through the project unit of work.

``ArchiveSession`` is the application boundary for H13. It validates the
authenticated project and the confirmed workspace-removal flag before any
writer call. When a process gate is supplied, the gate must confirm a
coordinated stop first; an active PTY or isolated helper is refused without
touching the stored row.

The scoped unit of work loads the session, calls
:meth:`WorkSession.archive <domain.entities.work_session.WorkSession.archive>`
inside the published writer, clears the writer owner, and persists the archived
state. Handovers and the plan graph live in other tables and stay readable;
archiving never deletes them and never removes the workspace directory. A
repeat of an already archived session returns the stored snapshot without a
second transition, so a recorded workspace removal cannot run twice.
"""

from __future__ import annotations

from typing import final

from application.use_cases.archive_session_protocol import (
    ArchiveSessionUnitOfWork,
    Principal,
    SessionProcessGate,
    SessionSnapshot,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class ArchiveSession:
    """Validate one archive request, then let the scoped writer commit it."""

    def __init__(
        self,
        uow: ArchiveSessionUnitOfWork,
        processes: SessionProcessGate | None = None,
    ) -> None:
        self._uow: ArchiveSessionUnitOfWork = uow
        self._processes: SessionProcessGate | None = processes

    async def archive(
        self,
        principal: Principal,
        session_id: str,
        workspace_removed: bool,
    ) -> SessionSnapshot:
        """Archive ``session_id`` and return its committed snapshot."""
        safe_session_id = _required_id(session_id, "session_id")
        removal_recorded = _confirmed_removal(workspace_removed)
        _authorize_project(principal, self._uow.project_id)
        await self._confirm_stopped(safe_session_id)
        return await self._uow.archive(safe_session_id, removal_recorded)

    async def execute(
        self,
        principal: Principal,
        session_id: str,
        workspace_removed: bool,
    ) -> SessionSnapshot:
        """Alias used by command routers that expose one ``execute`` method."""
        return await self.archive(principal, session_id, workspace_removed)

    async def _confirm_stopped(self, session_id: str) -> None:
        gate = self._processes
        if gate is None:
            return
        if not await gate.confirm_stopped(session_id):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"cannot archive session '{session_id}': its process is still running",
                hint="Stop the PTY or isolated helper, then retry session.archive",
                details={"check": "process_stopped", "session_id": session_id},
            )


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _confirmed_removal(value: object) -> bool:
    if not isinstance(value, bool):
        raise _invalid("workspace_removed must be a bool", check="workspace_removed")
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot archive a session in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "ArchiveSession",
    "ArchiveSessionUnitOfWork",
    "Principal",
    "SessionProcessGate",
    "SessionSnapshot",
]
