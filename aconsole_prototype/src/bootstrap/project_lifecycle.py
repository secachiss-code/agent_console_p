"""Activate or unload the E1 contour for one project id.

``activate`` authorizes the caller and delegates to D15, which is the
single-flight owner of the project writer, read pool, cache, and migrations.
A repeated activation of the same project returns the already published
generation; it does not create a second E1.

``deactivate`` first stops admitting the project, then releases its E3 and E2
contours, and only after that closes E1. The optional release hooks keep the
higher echelons decoupled from this module: B03 and B04 supply their own
project-scoped stops. A failing hook never prevents the remaining cleanup, and
the first failure is reported after the project writer has drained and the
read pool has returned its connections.

An activation that races a deactivation of the same id is refused with
``SERVER_BUSY``. Once deactivation finishes, an explicit activation builds the
next generation. ``close_before`` is final: a late command cannot open the
database again behind the owner's back.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import final

from application.use_cases.read_app_snapshot import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.keyed_loop_locks import KeyedLoopLocks
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

type ReleaseHook = Callable[[str], Awaitable[None]]


@final
class ProjectLifecycle:
    """Project-scoped owner of the E1 publication and its release order."""

    def __init__(
        self,
        registry: ProjectDbRegistry,
        *,
        release_e3: ReleaseHook | None = None,
        release_e2: ReleaseHook | None = None,
    ) -> None:
        self._registry: ProjectDbRegistry = registry
        self._release_e3: ReleaseHook | None = release_e3
        self._release_e2: ReleaseHook | None = release_e2
        self._gates: KeyedLoopLocks = KeyedLoopLocks()
        self._active: dict[str, ProjectResources] = {}
        self._closing: set[str] = set()
        self._closed: bool = False

    async def activate(
        self,
        project_id: str,
        principal: Principal,
    ) -> ProjectResources:
        """Authorize ``principal`` and return the published E1 for ``project_id``."""
        safe = _project_id(project_id)
        _authorize(principal, safe)
        async with self._gates[safe]:
            if self._closed or safe in self._closing:
                raise _busy(safe)
            resources = await self._registry.open(safe)
            self._active[safe] = resources
            return resources

    async def deactivate(self, project_id: str) -> None:
        """Stop the project, release E3 and E2, then drain and release E1."""
        safe = _project_id(project_id)
        self._closing.add(safe)
        try:
            async with self._gates[safe]:
                if safe not in self._active and not self._registry.is_open(safe) \
                        and self._registry.draining(safe) is None:
                    return
                errors: list[BaseException] = []
                await _release(self._release_e3, safe, errors)
                await _release(self._release_e2, safe, errors)
                try:
                    await self._registry.close(safe)
                except BaseException as error:
                    errors.append(error)
                finally:
                    self._forget_released(safe)
                if errors:
                    raise errors[0]
        finally:
            self._closing.discard(safe)

    async def close_before(self, deadline: float) -> None:
        """Release every published E1 before the daemon-wide deadline.

        The daemon has already closed E3 and E2, so this stage closes only the
        E1 contour and does not call the higher-echelon release hooks again.
        A project whose writer has not ended stays active, so a repeat waits again.
        """
        del deadline
        self._closed = True
        errors: list[BaseException] = []
        for project_id in self.active_project_ids:
            self._closing.add(project_id)
            try:
                async with self._gates[project_id]:
                    try:
                        await self._registry.close(project_id)
                    finally:
                        self._forget_released(project_id)
            except BaseException as error:
                errors.append(error)
            finally:
                self._closing.discard(project_id)
        if errors:
            raise errors[0]

    def _forget_released(self, project_id: str) -> None:
        if not self._registry.is_open(project_id) and self._registry.draining(project_id) is None:
            _ = self._active.pop(project_id, None)

    def writer(self, project_id: str) -> SqliteWriterThread | None:
        """The writer that holds the database now, also while it is draining."""
        resources = self._registry.get(project_id)
        return self._registry.draining(project_id) if resources is None else resources.writer

    def get(self, project_id: str) -> ProjectResources | None:
        """Return the published E1 without opening or authorizing anything."""
        return self._registry.get(project_id)

    def is_active(self, project_id: str) -> bool:
        """Report whether this lifecycle has published ``project_id``."""
        return project_id in self._active

    @property
    def active_project_ids(self) -> tuple[str, ...]:
        """The currently published project ids in stable order."""
        return tuple(sorted(self._active))


async def _release(
    hook: ReleaseHook | None,
    project_id: str,
    errors: list[BaseException],
) -> None:
    if hook is None:
        return
    try:
        await hook(project_id)
    except BaseException as error:
        errors.append(error)


def _project_id(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="project_id must be a non-empty string",
            details={"check": "project_id"},
        )
    return value


def _authorize(principal: Principal, project_id: str) -> None:
    if principal.project_id != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot activate project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _busy(project_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.SERVER_BUSY,
        category=ErrorCategory.INFRA,
        message=f"project {project_id} is closing",
        retryable=True,
        details={"check": "project_lifecycle", "project_id": project_id},
    )


__all__ = ["ProjectLifecycle", "ProjectResources", "ReleaseHook"]
