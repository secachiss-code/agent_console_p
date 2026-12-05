"""Admit and decode one hook before handing it to its typed writer.

The order is fixed: T03 confirms Origin, session token, and project ownership
from the request envelope; the authenticated tab is then bound to the same
project and to the tab named by the request; only after that is the bounded
body decoded and bound to the trusted project. A refused request never reads
the body and never calls the writer.

Idempotency belongs to the writer behind :class:`HookEventWriter`. A usage
event delegates to D16; other event types delegate to their broker. Both use
the durable key ``(tab_id, provider_event_id)`` and compare the body digest:
the same digest returns the first receipt, another digest raises
``INVALID_PARAMS`` with ``details.check == "digest"``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import NoReturn, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.hook_ingest_decode import decode_hook
from presentation.transport.hook_ingest_dto import (
    DEFAULT_MAX_BODY_BYTES,
    AuthenticatedTab,
    HookReceipt,
    HookRequest,
)
from presentation.transport.hook_ingest_protocol import HookEventWriter
from presentation.transport.loopback_guard import LoopbackGuard
from presentation.transport.loopback_protocol import ConfirmedProject


@final
class HookIngest:
    """Confirm the loopback caller and record one decoded hook event."""

    def __init__(
        self,
        ingest: HookEventWriter,
        allowed_origins: Iterable[str],
        *,
        guard: LoopbackGuard | None = None,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        status: Callable[[], object] | None = None,
    ) -> None:
        if max_body_bytes <= 0:
            raise ValueError("max_body_bytes must be positive")
        self._ingest: HookEventWriter = ingest
        self._guard: LoopbackGuard = (
            LoopbackGuard(frozenset(allowed_origins)) if guard is None else guard
        )
        self._max_body_bytes: int = max_body_bytes
        self._status: Callable[[], object] | None = status

    async def accept(
        self,
        request: HookRequest,
        tab: AuthenticatedTab,
    ) -> HookReceipt:
        """Return the writer receipt or raise before the writer is called."""
        confirmed = self._guard.invoke(
            request.transport,
            request.session,
            request.command,
            _confirmed_project,
        )
        _bind_tab(request, tab, confirmed)
        self._ensure_available()
        requested = (
            self._max_body_bytes if request.max_body_bytes is None else request.max_body_bytes
        )
        limit = min(self._max_body_bytes, requested)
        event = decode_hook(
            request.body,
            limit=limit,
            expected_project=confirmed,
            expected_tab=tab.tab_id,
            provider=request.provider or tab.provider,
        )
        return await self._ingest.record(tab, event)

    async def __call__(
        self,
        request: HookRequest,
        tab: AuthenticatedTab,
    ) -> HookReceipt:
        """Alias used by handler tables that call the object directly."""
        return await self.accept(request, tab)

    def _ensure_available(self) -> None:
        if self._status is None:
            return
        current = self._status()
        if isinstance(current, bool):
            available = current
        else:
            available = getattr(current, "available", True)
        if not isinstance(available, bool) or available:
            return
        reason = getattr(current, "reason", None)
        _refuse(
            ErrorCode.SERVER_BUSY,
            ErrorCategory.INFRA,
            "Ingest is unavailable",
            "Retry after Ingest publishes a ready status",
            {
                "check": "ingest",
                "reason": reason if isinstance(reason, str) else "ingest_unavailable",
            },
            retryable=True,
        )


def _confirmed_project(confirmed: ConfirmedProject) -> str:
    return confirmed.project_id


def _bind_tab(
    request: HookRequest,
    tab: AuthenticatedTab,
    confirmed_project: str,
) -> None:
    if not tab.tab_id or not tab.project_id:
        _refuse(
            ErrorCode.INGEST_TAB_MISMATCH,
            ErrorCategory.SECURITY,
            "Authenticated tab is missing its identity",
            "Authenticate the tab before sending hook events",
            {"check": "tab"},
        )
    if tab.project_id != confirmed_project:
        _refuse(
            ErrorCode.INGEST_TAB_MISMATCH,
            ErrorCategory.SECURITY,
            f"Tab project '{tab.project_id}' is outside confirmed project '{confirmed_project}'",
            "Use the tab of the confirmed session",
            {
                "check": "tab",
                "tab_id": tab.tab_id,
                "tab_project_id": tab.project_id,
            },
        )
    if request.tab_id and request.tab_id != tab.tab_id:
        _refuse(
            ErrorCode.INGEST_TAB_MISMATCH,
            ErrorCategory.SECURITY,
            f"Request tab '{request.tab_id}' is not the authenticated tab '{tab.tab_id}'",
            "Send the hook from the authenticated tab",
            {"check": "tab", "tab_id": request.tab_id},
        )


def _refuse(
    code: ErrorCode,
    category: ErrorCategory,
    message: str,
    hint: str,
    details: dict[str, object],
    *,
    retryable: bool = False,
) -> NoReturn:
    raise AconsoleError(
        code=code,
        category=category,
        message=message,
        retryable=retryable,
        hint=hint,
        details=details,
    )


async def accept(
    request: HookRequest,
    tab: AuthenticatedTab,
    *,
    ingest: HookEventWriter,
    allowed_origins: Iterable[str],
    guard: LoopbackGuard | None = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    status: Callable[[], object] | None = None,
) -> HookReceipt:
    """Module-level form of :meth:`HookIngest.accept` for command bindings."""
    service = HookIngest(
        ingest,
        allowed_origins,
        guard=guard,
        max_body_bytes=max_body_bytes,
        status=status,
    )
    return await service.accept(request, tab)


HookIngestRouter = HookIngest

__all__ = ["HookIngest", "HookIngestRouter", "accept"]
