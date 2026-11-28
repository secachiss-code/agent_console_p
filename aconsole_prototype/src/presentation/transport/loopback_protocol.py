"""Read-only view of a loopback request before the handler runs.

T02 supplies the decoded command. This module only names the attributes the
guard is allowed to read. ``payload.project_id`` is the claimed project and
the sole ownership input. The resource body is not part of the contract.
"""

from __future__ import annotations

from typing import Protocol


class TransportContext(Protocol):
    @property
    def origin(self) -> str: ...

    @property
    def token(self) -> str: ...


class SessionPowers(Protocol):
    """Powers of a session whose token has already been issued."""

    @property
    def project_id(self) -> str: ...

    @property
    def token(self) -> str: ...


class CommandPayload(Protocol):
    @property
    def project_id(self) -> str: ...


class ParsedCommand(Protocol):
    """Decoded RpcRequest. ``payload`` is the JSON-RPC params object."""

    @property
    def payload(self) -> CommandPayload: ...


class ConfirmedProject(Protocol):
    """Project the handler may touch. Taken from the confirmed session."""

    @property
    def project_id(self) -> str: ...
