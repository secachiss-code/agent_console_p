"""Return an archived work session to the active state through its project FSM.

``RestoreSession`` is the application boundary for H14. It validates the
authenticated project and the session id before any writer call. The scoped
unit of work loads the archived session, lets
:meth:`WorkSession.restore <domain.entities.work_session.WorkSession.restore>`
apply the domain verdict, and persists the active state with a guarded update.

A session whose workspace removal was recorded is refused by the domain and
stays archived. Restore never takes the writer lease or a PTY: the writer
owner stays free, and the workspace path, the linked plan node, and the
handover history remain untouched. A repeat restore of an active session
returns the stored snapshot without a second transition.
"""

from __future__ import annotations

from typing import final

from application.use_cases.restore_session_protocol import (
    Principal,
    RestoreSessionUnitOfWork,
    SessionSnapshot,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class RestoreSession:
    """Validate one restore request, then let the scoped writer commit it."""

    def __init__(self, uow: RestoreSessionUnitOfWork) -> None:
        self._uow: RestoreSessionUnitOfWork = uow

    async def restore(
        self,
        principal: Principal,
        session_id: str,
    ) -> SessionSnapshot:
        """Restore ``session_id`` and return its committed snapshot."""
        safe_session_id = _required_id(session_id, "session_id")
        _authorize_project(principal, self._uow.project_id)
        return await self._uow.restore(safe_session_id)

    async def execute(
        self,
        principal: Principal,
        session_id: str,
    ) -> SessionSnapshot:
        """Alias used by command routers that expose one ``execute`` method."""
        return await self.restore(principal, session_id)


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot restore a session in project {project_id}",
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
    "Principal",
    "RestoreSession",
    "RestoreSessionUnitOfWork",
    "SessionSnapshot",
]
