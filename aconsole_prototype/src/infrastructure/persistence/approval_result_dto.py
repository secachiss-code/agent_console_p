"""Result of one D21 approval decision attempt.

``DecisionOutcome`` separates the three ways an attempt can end:

- ``applied``  - this call changed the pending row.
- ``existing`` - another decision had already terminated the row.
- ``expired``  - the row is still pending but its hold window has passed.

``DecisionResult.status`` always carries the stored terminal status, so a
losing caller receives the decision that actually won.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus


class DecisionOutcome(StrEnum):
    APPLIED = "applied"
    EXISTING = "existing"
    EXPIRED = "expired"


_DECISION_BY_STATUS = {
    ApprovalStatus.APPROVED: ApprovalDecision.ALLOW,
    ApprovalStatus.REJECTED: ApprovalDecision.DENY,
    ApprovalStatus.RELEASED_TO_NATIVE: ApprovalDecision.RELEASE_TO_NATIVE,
    ApprovalStatus.EXPIRED: ApprovalDecision.TIMEOUT,
}


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """The stored outcome of one ``decide`` attempt."""

    approval_id: str
    outcome: DecisionOutcome
    status: ApprovalStatus
    resolved_at_epoch_ms: int | None = None

    @property
    def applied(self) -> bool:
        """True only for the call that changed the pending row."""
        return self.outcome is DecisionOutcome.APPLIED

    @property
    def existing(self) -> bool:
        """True when another decision had already terminated the row."""
        return self.outcome is DecisionOutcome.EXISTING

    @property
    def expired(self) -> bool:
        """True when this attempt found a pending row past its deadline."""
        return self.outcome is DecisionOutcome.EXPIRED

    @property
    def terminal(self) -> bool:
        """True when the stored row is no longer pending."""
        return self.status is not ApprovalStatus.PENDING

    @property
    def decision(self) -> ApprovalDecision | None:
        """The stored terminal decision, or ``None`` while still pending."""
        return _DECISION_BY_STATUS.get(self.status)


__all__ = ["DecisionOutcome", "DecisionResult"]
