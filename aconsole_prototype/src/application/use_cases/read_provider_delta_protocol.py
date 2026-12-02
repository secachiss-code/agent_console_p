"""Ports for the K09 provider delta boundary.

``SessionMessageReader`` returns messages after one provider cursor. The
cursor store keeps the last delivered position per ``(session_id,
provider_id)``; reading only observes it, while ACK advances it. Both ports may
be synchronous or asynchronous so a database adapter and an in-memory test
double fit the same use case.
"""

from __future__ import annotations

from collections.abc import Awaitable, Sequence
from typing import Protocol

from application.use_cases.read_provider_delta_dto import ProviderMessage
from application.use_cases.route_model_profile_dto import ProviderCursor


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project allowed to read the session transcript."""
        ...


class SessionMessageReader(Protocol):
    """Read one session transcript after an optional provider cursor."""

    @property
    def project_id(self) -> str:
        """The project this reader may serve."""
        ...

    def read_after(
        self,
        session_id: str,
        provider_cursor: ProviderCursor | None,
    ) -> Sequence[ProviderMessage] | Awaitable[Sequence[ProviderMessage]]:
        """Return messages after ``provider_cursor`` in provider order."""
        ...


class ProviderCursorStore(Protocol):
    """Read and compare-and-set one cursor per session and provider."""

    @property
    def project_id(self) -> str:
        """The project this store may serve."""
        ...

    def session_project(
        self,
        session_id: str,
    ) -> str | None | Awaitable[str | None]:
        """Return the owning project of ``session_id`` when it is known."""
        ...

    def read_cursor(
        self,
        session_id: str,
        provider_id: str,
    ) -> str | None | Awaitable[str | None]:
        """Return the confirmed token for one provider, or ``None``."""
        ...

    def advance_cursor(
        self,
        session_id: str,
        provider_id: str,
        expected: str | None,
        next_cursor: str,
    ) -> bool | Awaitable[bool]:
        """Advance only when the saved token still equals ``expected``."""
        ...


__all__ = ["Principal", "ProviderCursorStore", "SessionMessageReader"]
