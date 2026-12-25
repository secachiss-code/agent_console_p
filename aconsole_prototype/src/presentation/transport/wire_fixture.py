"""Loopback wire inputs for T06, T08, P07, W01, and B01.

Each request is an already decoded command plus the transport context and
the confirmed session. ``LOOPBACK_ORIGINS`` is the allow-list B01 passes to
``LoopbackGuard``. The resource body is a sentinel: admission must not read
or write it. Project ids and the bearer token are fixed fixture values.
"""

from __future__ import annotations

from dataclasses import dataclass

PROJECT_A = "prj_a"
PROJECT_B = "prj_b"
TOKEN_A = "token" + "-project-a"
ALLOWED_ORIGIN = "http://127.0.0.1"
LOCALHOST_ORIGIN = "http://localhost"
FOREIGN_ORIGIN = "https://external.example"
LOOPBACK_ORIGINS: frozenset[str] = frozenset((ALLOWED_ORIGIN, LOCALHOST_ORIGIN))
RESOURCE_BODY = b"untouched-resource"


@dataclass(frozen=True, slots=True)
class _Transport:
    origin: str
    token: str


@dataclass(frozen=True, slots=True)
class _Session:
    project_id: str
    token: str


@dataclass(frozen=True, slots=True)
class _Payload:
    project_id: str


@dataclass(slots=True)
class _Resource:
    body: bytes = RESOURCE_BODY
    reads: int = 0
    writes: int = 0

    def read(self) -> bytes:
        self.reads += 1
        return self.body

    def write(self, body: bytes) -> None:
        self.writes += 1
        self.body = body


@dataclass(frozen=True, slots=True)
class _Command:
    payload: _Payload
    resource: _Resource
    request_id: int
    method: str


@dataclass(frozen=True, slots=True)
class LoopbackRequest:
    """One decoded loopback call and the resource it must not touch."""

    transport: _Transport
    session: _Session
    command: _Command
    resource: _Resource


def loopback_request(
    *,
    origin: str,
    session_project: str,
    claimed_project: str,
    presented_token: str = TOKEN_A,
    session_token: str = TOKEN_A,
    body: bytes = RESOURCE_BODY,
    method: str = "app.snapshot",
    request_id: int = 4,
) -> LoopbackRequest:
    """Build one decoded call. ``request_id`` defaults to T02's valid id 4."""
    resource = _Resource(body=body)
    command = _Command(_Payload(claimed_project), resource, request_id, method)
    return LoopbackRequest(
        _Transport(origin, presented_token),
        _Session(session_project, session_token),
        command,
        resource,
    )


def foreign_origin_request() -> LoopbackRequest:
    """Valid project A token and an Origin outside the allow-list."""
    return loopback_request(
        origin=FOREIGN_ORIGIN,
        session_project=PROJECT_A,
        claimed_project=PROJECT_A,
        body=b"project-a-resource",
    )


def foreign_project_request() -> LoopbackRequest:
    """Allowed Origin, project A powers, and a payload that claims project B."""
    return loopback_request(
        origin=ALLOWED_ORIGIN,
        session_project=PROJECT_A,
        claimed_project=PROJECT_B,
        body=b"project-b-resource",
    )


def admitted_project_request() -> LoopbackRequest:
    """Allowed Origin, project A powers, and a payload that claims project A."""
    return loopback_request(
        origin=ALLOWED_ORIGIN,
        session_project=PROJECT_A,
        claimed_project=PROJECT_A,
        body=b"project-a-resource",
    )
