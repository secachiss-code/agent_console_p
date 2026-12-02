"""Server-side PTY ownership and input ports used by the binary router."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal


@dataclass(frozen=True, slots=True)
class PtyOwner:
    """The project and current writer tab of one live PTY."""

    project_id: str
    tab_id: str | None


class PtyTerminal(Protocol):
    """The server-side terminal directory and its input queue."""

    def owner_of(self, pty_id: UUID) -> PtyOwner | None:
        """Return the PTY owner, or ``None`` when the UUID is unknown."""
        ...

    def write_for_writer(
        self,
        principal: Principal,
        pty_id: UUID,
        payload: bytes,
    ) -> object:
        """Queue one whole payload, or raise without writing a partial chunk."""
        ...


__all__ = ["PtyOwner", "PtyTerminal"]
