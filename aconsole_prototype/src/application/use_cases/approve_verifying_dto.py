"""Value object returned by the H19 verification approval.

The snapshot mirrors the committed plan-node row together with the receipt
evidence that authorized the transition. The domain status stays an enum, while
the aliases keep the value easy to consume from command handlers that spell the
approved state as text.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import NodeStatus


@dataclass(frozen=True, slots=True)
class NodeSnapshot:
    """The committed state of one node after its verification was approved."""

    node_id: str
    node_key: str
    status: NodeStatus
    fence: int
    plan_id: str = ""
    previous_status: NodeStatus = NodeStatus.VERIFYING
    attempts_used: int = 0
    max_attempts: int = 0
    version: int = 0
    lease_id: str | None = None
    lease_tab_id: str | None = None
    lease_boot_id: str | None = None
    lease_expires_at: float = 0.0
    receipt_id: str = ""
    expected_hash: str = ""
    receipt_state_hash: str = ""
    receipt_tier: int = 0
    attempt_id: str = ""
    updated_at_epoch_ms: int = 0
    changed: bool = True

    @property
    def approved(self) -> bool:
        """True when the committed node reached the terminal done state."""
        return self.status is NodeStatus.DONE

    @property
    def is_approved(self) -> bool:
        """Alias used by callers that name the predicate explicitly."""
        return self.approved

    @property
    def status_text(self) -> str:
        """The persisted status value for text-oriented consumers."""
        return self.status.value

    @property
    def receipt_matched(self) -> bool:
        """True when the stored receipt hash equals the operator's hash."""
        return bool(self.expected_hash) and self.expected_hash == self.receipt_state_hash

    @property
    def approved_at_epoch_ms(self) -> int:
        """The commit stamp of the approval."""
        return self.updated_at_epoch_ms


__all__ = ["NodeSnapshot"]
