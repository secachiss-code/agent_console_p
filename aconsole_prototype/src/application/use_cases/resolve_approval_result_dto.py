"""The single terminal outcome returned to every approval waiter."""

from __future__ import annotations

from dataclasses import dataclass, replace

from application.use_cases.resolve_approval_enums import ApprovalOutcome
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus

_DECISION_BY_STATUS = {
    ApprovalStatus.APPROVED: ApprovalDecision.ALLOW,
    ApprovalStatus.REJECTED: ApprovalDecision.DENY,
    ApprovalStatus.RELEASED_TO_NATIVE: ApprovalDecision.RELEASE_TO_NATIVE,
    ApprovalStatus.EXPIRED: ApprovalDecision.TIMEOUT,
}


@dataclass(frozen=True, slots=True)
class ApprovalResult:
    """The stored outcome of one ``resolve`` attempt."""

    approval_id: str
    status: ApprovalStatus
    decision: ApprovalDecision | None = None
    applied: bool = False
    existing: bool = False
    expired_outcome: bool = False
    native_fallback: bool = False
    resolved_at_epoch_ms: int | None = None
    project_id: str = ""
    session_id: str = ""
    tab_id: str = ""
    event_id: str = ""
    nonce: str = ""
    input_sha256: str = ""
    reason: str | None = None

    @property
    def terminal(self) -> bool:
        return self.status is not ApprovalStatus.PENDING

    @property
    def pending(self) -> bool:
        return self.status is ApprovalStatus.PENDING

    @property
    def expired(self) -> bool:
        return self.expired_outcome or self.status is ApprovalStatus.EXPIRED

    @property
    def approved(self) -> bool:
        return self.status is ApprovalStatus.APPROVED

    @property
    def denied(self) -> bool:
        return self.status is ApprovalStatus.REJECTED

    @property
    def released(self) -> bool:
        return self.status is ApprovalStatus.RELEASED_TO_NATIVE

    @property
    def fallback(self) -> bool:
        return self.native_fallback

    @property
    def fallback_to_native(self) -> bool:
        return self.native_fallback

    @property
    def timed_out(self) -> bool:
        return self.decision is ApprovalDecision.TIMEOUT

    @property
    def existed(self) -> bool:
        return self.existing

    @property
    def already_resolved(self) -> bool:
        return self.existing

    @property
    def choice(self) -> ApprovalDecision | None:
        return self.decision

    @property
    def allowed(self) -> bool:
        return self.approved

    @property
    def released_to_native(self) -> bool:
        return self.released

    @property
    def is_applied(self) -> bool:
        return self.applied

    @property
    def is_terminal(self) -> bool:
        return self.terminal

    @property
    def to_native(self) -> bool:
        return self.native_fallback

    @property
    def outcome(self) -> ApprovalOutcome:
        if self.applied:
            return ApprovalOutcome.APPLIED
        if self.existing:
            return ApprovalOutcome.EXISTING
        if self.expired_outcome or self.pending:
            return ApprovalOutcome.EXPIRED
        return ApprovalOutcome.EXISTING

    @property
    def outcome_value(self) -> str:
        return self.outcome.value

    @property
    def status_text(self) -> str:
        return self.status.value

    @property
    def digest(self) -> str:
        return self.input_sha256

    @property
    def decision_value(self) -> str | None:
        return None if self.decision is None else self.decision.value

    @property
    def resolved_at_ms(self) -> int | None:
        return self.resolved_at_epoch_ms

    @property
    def resolved_by(self) -> str | None:
        if not self.terminal:
            return None
        return "timeout" if self.decision is ApprovalDecision.TIMEOUT else "user"

    def as_existing(self) -> ApprovalResult:
        """Return the same stored outcome to a caller that lost the CAS."""
        return replace(self, applied=False, existing=True, reason=self.reason or "existing")


def decision_for_status(status: ApprovalStatus) -> ApprovalDecision | None:
    """Return the decision represented by a stored terminal status."""
    return _DECISION_BY_STATUS.get(status)


__all__ = ["ApprovalResult", "decision_for_status"]
