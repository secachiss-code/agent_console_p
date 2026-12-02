"""Ports used by the H13 archive of a stopped work session.

The archive boundary persists a terminal session state only after the caller
has confirmed that the session process is gone. ``SessionProcessGate`` is that
confirmation port: an implementation may consult the live PTY registry, while
tests can supply a deterministic gate. The unit of work owns the database
transaction; it never commits.
"""

from __future__ import annotations

from typing import Protocol

from contracts.snapshot_dto import SessionSnapshot


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...


class SessionProcessGate(Protocol):
    """Confirmation that a session no longer has a live PTY or helper."""

    async def confirm_stopped(self, session_id: str) -> bool:
        """Return true only after a coordinated stop of the session process."""
        ...


class ArchiveSessionUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def archive(
        self,
        session_id: str,
        workspace_removed: bool,
    ) -> SessionSnapshot:
        """Archive one session and return the committed snapshot."""
        ...


__all__ = [
    "ArchiveSessionUnitOfWork",
    "Principal",
    "SessionProcessGate",
    "SessionSnapshot",
]
