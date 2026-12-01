"""Register a project session exactly once per external request id.

``CreateSession`` is the application boundary for H23. It checks the
authenticated project, the allowed agent profile, and the stored project root
from D23 before the writer is called. The unit of work reserves a session id
and the canonical request digest, prepares the workspace, and publishes the
``WorkSession`` row only after that preparation succeeds.

A repeated request with the same digest returns the first session snapshot.
The same request id with a different title or profile is rejected before any
new row is written.
"""

from __future__ import annotations

import hashlib
from typing import final

from application.use_cases.create_session_protocol import (
    Principal,
    ProfileRegistry,
    ProjectRoots,
    SessionCreateUnitOfWork,
)
from contracts.snapshot_dto import SessionSnapshot
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue


@final
class CreateSession:
    """Validate one create request, then let the scoped writer register it."""

    def __init__(
        self,
        uow: SessionCreateUnitOfWork,
        roots: ProjectRoots,
        profiles: ProfileRegistry,
    ) -> None:
        self._uow: SessionCreateUnitOfWork = uow
        self._roots: ProjectRoots = roots
        self._profiles: ProfileRegistry = profiles

    async def execute(
        self,
        principal: Principal,
        request_id: str,
        title: str,
        profile_id: str,
    ) -> SessionSnapshot:
        """Create ``request_id`` once and return the committed session snapshot."""
        project_id = _authorize(principal, self._uow.project_id)
        safe_request_id = _required_id(request_id, "request_id")
        safe_title = _required_text(title, "title")
        safe_profile_id = _required_id(profile_id, "profile_id")
        self._profiles.ensure_allowed(safe_profile_id)
        root = self._roots.find(principal, project_id)
        root_path = _required_root(root.root_path)
        actor_id = _required_id(principal.actor_id, "actor_id")
        return await self._uow.insert_session_once(
            project_id,
            safe_request_id,
            safe_title,
            safe_profile_id,
            root_path,
            actor_id,
        )


def request_digest(title: str, profile_id: str) -> str:
    """Hash the validated create payload as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {"title": title, "profile_id": profile_id}
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scope_key(project_id: str, actor_id: str) -> str:
    """Encode the replay scope as a canonical JSON tuple, never by concatenation."""
    payload: list[JsonValue] = [project_id, actor_id]
    return JsonSerializer.dumps(payload)


def _authorize(principal: Principal, project_id: str) -> str:
    if principal.project_id != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot create a session in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    return project_id


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _required_root(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise AconsoleError(
            code=ErrorCode.POLICY_UNSUPPORTED,
            category=ErrorCategory.INFRA,
            message="Project root is not a usable path",
            hint="Repair the projects_registry root_path",
            details={"check": "root"},
        )
    return value


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "CreateSession",
    "Principal",
    "ProfileRegistry",
    "ProjectRoots",
    "SessionCreateUnitOfWork",
    "request_digest",
    "scope_key",
]
