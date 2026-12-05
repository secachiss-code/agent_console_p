"""Finish one pending approval exactly once.

T07 indexes the pending card by ``(session_id, tab_id, event_id)`` and keeps
the nonce, action digest, and 540 s deadline with it. Every caller shares one
shielded future. A decision first passes the context checks, then races the
other decisions through the single D21 pending-guarded UPDATE. Only the call
that changed the row publishes the terminal result; every other waiter,
including a late request after the row was settled, receives that stored
outcome. At or after the deadline Allow, Deny, and Release lose to Timeout,
which returns control to the native CLI.

A caller that cancels its own HTTP wait cannot cancel the shared future. When
the last waiter leaves, the card is settled as a native fallback and removed
from the pending index. The deadline watcher is cancelled with the same CAS.
"""

from __future__ import annotations

from typing import final

from application.use_cases.resolve_approval_base import _RuntimeBase
from application.use_cases.resolve_approval_commit import _CommitMixin
from application.use_cases.resolve_approval_compat import _CompatMixin
from application.use_cases.resolve_approval_dto import (
    APPROVAL_HOLD_MS,
    ApprovalOutcome,
    ApprovalPending,
    ApprovalResult,
)
from application.use_cases.resolve_approval_flow import _FlowMixin
from application.use_cases.resolve_approval_protocol import (
    Clock,
    DecisionWriter,
    PendingSource,
    Principal,
    TerminalPublisher,
)
from application.use_cases.resolve_approval_registry import _RegistryMixin
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus


@final
class ResolveApproval(_CompatMixin, _FlowMixin, _CommitMixin, _RegistryMixin):
    """Resolve one pending approval and distribute its terminal outcome."""


async def resolve(
    principal: Principal,
    approval_id: str,
    nonce: str,
    choice: ApprovalDecision,
    *,
    broker: object | None = None,
    writer: object | None = None,
    clock: Clock | object | None = None,
    publisher: TerminalPublisher | object | None = None,
) -> ApprovalResult:
    """Module-level form of :meth:`ResolveApproval.resolve`."""
    service = (
        broker
        if isinstance(broker, ResolveApproval)
        else ResolveApproval(
            writer if writer is not None else broker,
            clock=clock,
            publisher=publisher,
        )
    )
    return await service.resolve(principal, approval_id, nonce, choice)


async def resolve_once(
    first: object,
    second: object | None = None,
    third: object | None = None,
    fourth: object | None = None,
    *,
    broker: object | None = None,
    writer: object | None = None,
    clock: Clock | object | None = None,
    publisher: TerminalPublisher | object | None = None,
    principal: object | None = None,
    choice: ApprovalDecision | None = None,
    response: ApprovalDecision | None = None,
) -> ApprovalResult:
    """Module-level compatibility form of :meth:`ResolveApproval.resolve_once`."""
    service = (
        broker
        if isinstance(broker, ResolveApproval)
        else ResolveApproval(
            writer if writer is not None else broker,
            clock=clock,
            publisher=publisher,
        )
    )
    return await service.resolve_once(
        first,
        second,
        third,
        fourth,
        principal=principal,
        choice=choice,
        response=response,
    )


ApprovalBroker = ResolveApproval
ApprovalHold = ResolveApproval
ApprovalResolver = ResolveApproval
ResolveApprovalUseCase = ResolveApproval
resolve_approval = resolve

__all__ = [
    "APPROVAL_HOLD_MS",
    "ApprovalBroker",
    "ApprovalDecision",
    "ApprovalHold",
    "ApprovalOutcome",
    "ApprovalPending",
    "ApprovalResolver",
    "ApprovalResult",
    "ApprovalStatus",
    "Clock",
    "DecisionWriter",
    "PendingSource",
    "Principal",
    "ResolveApproval",
    "ResolveApprovalUseCase",
    "TerminalPublisher",
    "_RuntimeBase",
    "resolve",
    "resolve_approval",
    "resolve_once",
]
