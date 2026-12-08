"""Admit a loopback client before its handler runs.

Origin is read from the transport context and compared to the allow-list.
Powers are confirmed by comparing the presented token with the confirmed
session token. The project id claimed in the command payload is the only
ownership input. The resource body is not read or written. The handler is
called only after all three checks, and it receives the session project.

Refusals use the loopback ingest codes for the check that failed.
``INGEST_ORIGIN_FORBIDDEN`` is an Origin outside the allow-list.
``INGEST_UNAUTHORIZED`` is an unconfirmed token or a foreign project.
``INGEST_PAYLOAD_INVALID`` is a payload that does not name a project.
The guard raises ``AconsoleError`` itself and does not build a JSON-RPC
envelope. The decoded request id stays on the command for the caller.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.loopback_protocol import (
    ConfirmedProject,
    ParsedCommand,
    SessionPowers,
    TransportContext,
)


@dataclass(frozen=True, slots=True)
class _Confirmed:
    project_id: str


class LoopbackGuard:
    """Check Origin, session powers, and project ownership, then call the handler."""

    def __init__(self, allowed_origins: frozenset[str]) -> None:
        self._allowed_origins: frozenset[str] = allowed_origins

    def invoke[T](
        self,
        transport: TransportContext,
        session: SessionPowers,
        command: ParsedCommand,
        handler: Callable[[ConfirmedProject], T],
    ) -> T:
        """Return ``handler(confirmed)`` or raise before the handler is called."""
        origin = transport.origin
        if origin not in self._allowed_origins:
            _reject(
                ErrorCode.INGEST_ORIGIN_FORBIDDEN,
                ErrorCategory.SECURITY,
                f"Origin '{origin}' is outside the loopback allow-list",
                "Send the request with an allowed loopback Origin",
                "origin",
            )
        if session.project_id == "" or not _tokens_confirm(transport.token, session.token):
            _reject(
                ErrorCode.INGEST_UNAUTHORIZED,
                ErrorCategory.SECURITY,
                "Loopback session powers are not confirmed",
                "Present the bearer token of a confirmed session",
                "session",
            )
        claimed = command.payload.project_id
        if claimed == "":
            _reject(
                ErrorCode.INGEST_PAYLOAD_INVALID,
                ErrorCategory.VALIDATION,
                "Command payload does not name a project",
                "Send the project id the confirmed session is allowed to access",
                "payload",
            )
        if claimed != session.project_id:
            _reject(
                ErrorCode.INGEST_UNAUTHORIZED,
                ErrorCategory.SECURITY,
                f"Resource project '{claimed}' is outside confirmed project '{session.project_id}'",
                "Request a resource that belongs to the confirmed session project",
                "ownership",
            )
        confirmed = _Confirmed(project_id=session.project_id)
        return handler(confirmed)


def _tokens_confirm(presented: str, expected: str) -> bool:
    if presented == "" or expected == "":
        return False
    return hmac.compare_digest(presented.encode(), expected.encode())


def _reject(
    code: ErrorCode,
    category: ErrorCategory,
    message: str,
    hint: str,
    check: str,
) -> NoReturn:
    raise AconsoleError(
        code=code,
        category=category,
        message=message,
        hint=hint,
        details={"check": check},
    )
