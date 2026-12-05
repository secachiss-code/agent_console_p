"""Request values for the hook-ingest boundary.

``HookRequest`` keeps the already decoded transport context and session apart
from the bounded body, so T03 can refuse a caller before the body is read.
The request envelope names the claimed project and, when present, the tab
selected by the caller. ``AuthenticatedTab`` is the tab and project that the
loopback admission already confirmed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from presentation.transport.loopback_protocol import SessionPowers, TransportContext

DEFAULT_MAX_BODY_BYTES = 256 * 1024


class _Claim(Protocol):
    @property
    def project_id(self) -> str: ...


class _Command(Protocol):
    @property
    def payload(self) -> _Claim: ...


@dataclass(frozen=True, slots=True)
class _HookClaim:
    project_id: str


@dataclass(frozen=True, slots=True)
class _HookCommand:
    project_id: str

    @property
    def payload(self) -> _HookClaim:
        return _HookClaim(self.project_id)


@dataclass(frozen=True, slots=True)
class HookRequest:
    """One loopback hook call before admission and body decoding."""

    transport: TransportContext
    session: SessionPowers
    body: bytes | bytearray | memoryview | str
    project_id: str = ""
    tab_id: str = ""
    provider: str = ""
    method: str = "hook"
    max_body_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.max_body_bytes is not None and self.max_body_bytes <= 0:
            raise ValueError("max_body_bytes must be positive")

    @property
    def command(self) -> _Command:
        return _HookCommand(self.project_id)

    @property
    def claimed_project_id(self) -> str:
        return self.project_id

    @property
    def raw_body(self) -> bytes:
        return _body_bytes(self.body)

    @property
    def body_bytes(self) -> bytes:
        return _body_bytes(self.body)

    @property
    def payload(self) -> bytes:
        return _body_bytes(self.body)


@dataclass(frozen=True, slots=True)
class AuthenticatedTab:
    """The tab and project already confirmed by the loopback admission."""

    tab_id: str
    project_id: str
    session_id: str = ""
    token: str = field(default="", repr=False)
    provider: str = ""

    @property
    def id(self) -> str:
        return self.tab_id

    @property
    def agent_kind(self) -> str:
        return self.provider

    @property
    def kind(self) -> str:
        return self.provider


def _body_bytes(body: object) -> bytes:
    if isinstance(body, str):
        return body.encode("utf-8")
    if isinstance(body, bytes):
        return body
    if isinstance(body, bytearray):
        return bytes(body)
    if isinstance(body, memoryview):
        return body.tobytes()
    raise TypeError("hook body must be bytes, bytearray, memoryview, or str")


__all__ = [
    "AuthenticatedTab",
    "DEFAULT_MAX_BODY_BYTES",
    "HookRequest",
]
