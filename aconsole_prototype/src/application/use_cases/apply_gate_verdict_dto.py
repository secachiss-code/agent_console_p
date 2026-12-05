"""Value object returned by the H25 gate-verdict application.

The snapshot mirrors the committed plan node and attempt rows together with
the receipt evidence that authorized the transition. The domain statuses stay
enums, while the aliases keep the value easy to consume from command handlers
that spell the resulting states as text.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import AttemptStatus, NodeStatus


@dataclass(frozen=True, slots=True)
class VerdictApplication:
    """One gate verdict attached to its current attempt and fence."""

    job_id: str
    receipt_id: str
    node_id: str
    attempt_id: str
    fence: int
    previous_status: NodeStatus
    status: NodeStatus
    previous_attempt_status: AttemptStatus
    attempt_status: AttemptStatus
    passed: bool
    verified_oid: str
    state_hash: str
    node_key: str = ""
    plan_id: str = ""
    version: int = 0
    updated_at_epoch_ms: int = 0
    replayed: bool = False

    @property
    def applied(self) -> bool:
        """True only for the first application of this receipt to the attempt."""
        return not self.replayed

    @property
    def changed(self) -> bool:
        """True only when this call moved the node and attempt rows."""
        return self.applied

    @property
    def created(self) -> bool:
        """Alias used by callers that report the first application."""
        return self.applied

    @property
    def node_status(self) -> NodeStatus:
        """The committed node status."""
        return self.status

    @property
    def attempt_state(self) -> AttemptStatus:
        """The committed attempt status."""
        return self.attempt_status

    @property
    def status_text(self) -> str:
        """The persisted node status value."""
        return self.status.value

    @property
    def attempt_status_text(self) -> str:
        """The persisted attempt status value."""
        return self.attempt_status.value

    @property
    def receipt_passed(self) -> bool:
        """True when the applied gate verdict passed."""
        return self.passed

    @property
    def accepted_commit_oid(self) -> str:
        """The OID actually checked by I15, never the requested target by name."""
        return self.verified_oid

    @property
    def report_ref(self) -> str:
        """The receipt id exposed as the validated report reference."""
        return self.receipt_id


__all__ = ["VerdictApplication"]
