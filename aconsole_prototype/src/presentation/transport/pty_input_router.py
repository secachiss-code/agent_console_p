"""Bind binary PTY input to the tab that currently owns the writer.

The WebSocket gateway already decodes one binary message into a P01 frame and
passes ``(principal, pty_id, payload)`` to its input sink. ``dispatch`` is the
raw-frame entry used when a caller has not decoded the frame yet. Both paths
meet in :meth:`PtyInputRouter.write_for_writer`:

* an unknown PTY UUID is a validation error;
* a PTY of another project is a security error;
* a tab that is not the current writer is refused with ``WORKTREE_BUSY``.

The owner lookup and the tab comparison happen in one synchronous step before
the terminal is asked for a write, so a completed A→B handoff makes A's next
frame fail even though the PTY UUID did not change. A refused frame never
reaches the terminal, and the terminal owns queue-level overflow: its write is
all-or-nothing, so a full input queue raises without leaving a partial chunk.

``PtyOwner`` is the server-side view the terminal exposes for a PTY. A real
adapter resolves the PTY to its session and reads the session's current
``writer_tab_id``; a terminal without an active writer returns ``tab_id=None``
and input is refused until a tab acquires the writer.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable
from typing import final
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal
from contracts.pty_frame import PtyFrame, PtyFrameKind, decode_pty_frame
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.pty_input_protocol import PtyOwner, PtyTerminal


@final
class PtyInputRouter:
    """Decode PTY input and admit only the current writer tab."""

    def __init__(self, terminal: PtyTerminal) -> None:
        self._terminal: PtyTerminal = terminal

    async def dispatch(self, principal: Principal, raw: bytes) -> None:
        """Decode one P01 INPUT frame and route its payload to the writer."""
        frame = _decode_input(raw)
        await self.write_for_writer(principal, frame.pty_id, frame.payload)

    async def write_for_writer(
        self,
        principal: Principal,
        pty_id: UUID,
        payload: bytes,
    ) -> None:
        """Admit the principal tab, then hand the payload to the terminal queue."""
        owner = self._terminal.owner_of(pty_id)
        _authorize(principal, pty_id, owner)
        data = bytes(payload)
        try:
            result = self._terminal.write_for_writer(principal, pty_id, data)
            if inspect.isawaitable(result):
                _ = await _await(result)
        except AconsoleError:
            raise
        except Exception as error:
            # The terminal refuses a whole chunk when its input queue is full.
            # PtySession documents that a refused chunk is not partially queued.
            raise _input_refused(error) from error

    async def __call__(
        self,
        principal: Principal,
        pty_id: UUID,
        payload: bytes,
    ) -> None:
        """Satisfy the W01 three-argument ``PtyInputSink`` contract."""
        await self.write_for_writer(principal, pty_id, payload)


def _decode_input(raw: bytes) -> PtyFrame:
    try:
        return decode_pty_frame(raw, expected=PtyFrameKind.INPUT)
    except (TypeError, ValueError) as error:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="invalid PTY input frame",
            hint="Send a 0x02 frame with a 16-byte UUID and at most 32 KiB",
            details={"check": "frame"},
        ) from error


def _authorize(principal: Principal, pty_id: UUID, owner: PtyOwner | None) -> None:
    if owner is None:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="PTY input targets an unknown UUID",
            hint="Subscribe to a live PTY before sending input",
            details={"check": "pty_id", "pty_id": str(pty_id)},
        )
    if principal.project_id != owner.project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot write to PTY of project {owner.project_id}",
            details={
                "check": "project",
                "project_id": owner.project_id,
                "pty_id": str(pty_id),
            },
        )
    if owner.tab_id is None or principal.tab_id != owner.tab_id:
        raise AconsoleError(
            code=ErrorCode.WORKTREE_BUSY,
            category=ErrorCategory.DOMAIN,
            message=f"PTY '{pty_id}' is owned by tab '{owner.tab_id}'",
            hint="Acquire the writer or hand it off before sending PTY input",
            details={
                "check": "writer",
                "owner_tab_id": owner.tab_id,
                "pty_id": str(pty_id),
            },
        )


async def _await(value: Awaitable[object]) -> object:
    return await value


def _input_refused(error: Exception) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.SERVER_BUSY,
        category=ErrorCategory.INFRA,
        message="PTY refused the input chunk",
        retryable=True,
        hint="Retry after the terminal drains its input queue",
        details={"check": "pty_input", "reason": str(error)},
    )


__all__ = ["PtyInputRouter", "PtyOwner", "PtyTerminal"]
