"""Private runtime objects shared by the T07 mixins."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from application.use_cases.resolve_approval_dto import ApprovalPending, ApprovalResult


@dataclass(slots=True)
class _Entry:
    """One pending card shared by all of its waiters."""

    pending: ApprovalPending
    waiters: int = 0
    timer: asyncio.TimerHandle | None = None
    terminal: ApprovalResult | None = None
    future: asyncio.Future[ApprovalResult] | None = None
    lock: asyncio.Lock | None = None

    def ensure_loop_state(self) -> asyncio.Future[ApprovalResult]:
        if self.future is None:
            self.future = asyncio.get_running_loop().create_future()
        if self.lock is None:
            self.lock = asyncio.Lock()
        return self.future

    def cancel_timer(self) -> None:
        timer = self.timer
        self.timer = None
        if timer is not None:
            timer.cancel()


@dataclass(frozen=True, slots=True)
class _ContextPrincipal:
    """A principal reconstructed for a late or old-style decision call."""

    project_id: str = ""
    session_id: str = ""
    tab_id: str = ""
    digest: str = ""
    event_id: str = ""


class _CallableViews(tuple[ApprovalPending, ...]):
    """A tuple that also supports the historical ``pending_views()`` call."""

    def __call__(self) -> tuple[ApprovalPending, ...]:
        return tuple(self)


__all__ = ["_CallableViews", "_ContextPrincipal", "_Entry"]
