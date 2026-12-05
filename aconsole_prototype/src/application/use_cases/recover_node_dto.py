"""Value objects exchanged by the H06 manual accepted recovery."""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import NodeStatus


@dataclass(frozen=True, slots=True)
class RecoveryReceipt:
    """The committed manual acceptance of one exhausted plan node."""

    node_id: str
    plan_id: str
    node_key: str
    status: NodeStatus
    commit_oid: str
    report_ref: str
    attempts_used: int
    max_attempts: int
    version: int
    accepted_at_epoch_ms: int
    replayed: bool = False

    @property
    def created(self) -> bool:
        """True only for the first commit of this node recovery."""
        return not self.replayed

    @property
    def audit_count(self) -> int:
        """One durable recovery audit is written only for a first commit."""
        return 1 if self.created else 0

    @property
    def accepted_commit_oid(self) -> str:
        """Alias matching the stored plan-node column."""
        return self.commit_oid

    @property
    def accepted_report_ref(self) -> str:
        """Alias matching the stored plan-node column."""
        return self.report_ref


__all__ = ["RecoveryReceipt"]
