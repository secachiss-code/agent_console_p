"""Ports and result value of the H11 writer acquire."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from domain.enums.domain_enums import SessionStatus


class Principal(Protocol):
    """The authenticated caller, already narrowed to one project and tab."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def tab_id(self) -> str:
        """The browser tab that requests the writer."""
        ...


class AcquireWriterUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def acquire(self, session_id: str, tab_id: str) -> WriterState:
        """Load the session, acquire its writer, and persist the owner."""
        ...


@dataclass(frozen=True, slots=True)
class WriterState:
    """The committed writer owner and session status."""

    session_id: str
    project_id: str
    writer_tab_id: str | None
    status: SessionStatus

    @property
    def owner_tab_id(self) -> str | None:
        """Alias used by callers that report the busy owner."""
        return self.writer_tab_id

    def is_owned_by(self, tab_id: str) -> bool:
        return self.writer_tab_id == tab_id


__all__ = ["AcquireWriterUnitOfWork", "Principal", "WriterState"]
