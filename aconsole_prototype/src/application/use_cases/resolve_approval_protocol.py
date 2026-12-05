"""Ports used by the T07 approval resolution use case."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.resolve_approval_dto import ApprovalPending, ApprovalResult
from domain.enums.domain_enums import ApprovalDecision


class Principal(Protocol):
    """The authenticated caller already narrowed to one project and tab."""

    @property
    def project_id(self) -> str:
        """The project that owns the pending approval."""
        ...


class DecisionWriter(Protocol):
    """D21's atomic pending-guarded decision write."""

    async def decide(
        self,
        session_id: str,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        now_ms: int,
    ) -> object:
        """Return the applied or already stored decision for one approval."""
        ...


class Clock(Protocol):
    """Millisecond wall clock used for the 540 s hold window."""

    def now_ms(self) -> int:
        """Return the current epoch time in milliseconds."""
        ...


class TerminalPublisher(Protocol):
    """The post-commit publication port for one terminal approval."""

    async def approval_resolved(self, result: ApprovalResult) -> None:
        """Publish the committed terminal result exactly once."""
        ...


class PendingSource(Protocol):
    """An optional durable source of one pending approval card."""

    def load(self, approval_id: str) -> ApprovalPending | None:
        """Return the pending card or ``None`` when it is unknown."""
        ...


__all__ = [
    "Clock",
    "DecisionWriter",
    "PendingSource",
    "Principal",
    "TerminalPublisher",
]
