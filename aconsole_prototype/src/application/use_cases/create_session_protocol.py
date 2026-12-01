"""Ports and result contracts of the H23 session registration."""

from __future__ import annotations

from collections.abc import Set
from pathlib import Path
from typing import Protocol

from contracts.snapshot_dto import SessionSnapshot


class ProjectAccess(Protocol):
    """The verified project ids a principal may address."""

    @property
    def project_ids(self) -> Set[str]:
        """Projects included in the authenticated access context."""
        ...


class ProjectRoot(Protocol):
    """The stored root returned by D23."""

    @property
    def root_path(self) -> str:
        """Canonical project root path."""
        ...


class ProjectRoots(Protocol):
    """D23 lookup used to turn a saved project id into its root."""

    def find(self, access: ProjectAccess, project_id: str) -> ProjectRoot:
        """Return the stored root when ``access`` includes ``project_id``."""
        ...


class ProfileRegistry(Protocol):
    """The allowed agent profile registry used before a session is reserved."""

    def ensure_allowed(self, profile_id: str) -> None:
        """Return normally when ``profile_id`` is registered, else raise."""
        ...


class Principal(ProjectAccess, Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def actor_id(self) -> str:
        """The stable actor identity included in the replay scope."""
        ...


class WorktreePreparer(Protocol):
    """Prepare and remove the workspace reserved for one session id."""

    async def prepare(self, path: Path) -> None:
        """Create ``path``; a repeat for the same session is a no-op."""
        ...

    async def cleanup(self, path: Path) -> None:
        """Remove only the partial workspace for one session id."""
        ...


class SessionCreateUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def insert_session_once(
        self,
        project_id: str,
        request_id: str,
        title: str,
        profile_id: str,
        root_path: str,
        actor_id: str,
    ) -> SessionSnapshot:
        """Reserve, prepare, and publish one session per request id."""
        ...


__all__ = [
    "Principal",
    "ProfileRegistry",
    "ProjectAccess",
    "ProjectRoot",
    "ProjectRoots",
    "SessionCreateUnitOfWork",
    "WorktreePreparer",
]
