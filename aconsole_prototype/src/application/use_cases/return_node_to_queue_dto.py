"""Value object returned by the H17 return-to-queue transition.

The snapshot mirrors the committed plan-node row plus the fence that was
retired and the running attempts that the writer detached. The domain status
stays an enum, while the aliases keep the value easy to consume from command
handlers that spell the queue state as text.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from domain.enums.domain_enums import NodeStatus


@dataclass(frozen=True, slots=True)
class NodeSnapshot:
    """The committed state of one node after it returned to the queue."""

    node_id: str
    node_key: str
    status: NodeStatus
    fence: int
    plan_id: str = ""
    previous_fence: int = 0
    attempts_used: int = 0
    max_attempts: int = 0
    version: int = 0
    lease_id: str | None = None
    lease_tab_id: str | None = None
    lease_boot_id: str | None = None
    lease_expires_at: float = 0.0
    released_attempt_ids: tuple[str, ...] = field(default_factory=tuple)
    updated_at_epoch_ms: int = 0

    @property
    def queued(self) -> bool:
        """True when the committed node is available to the ready projection."""
        return self.status is NodeStatus.PENDING

    @property
    def returned_to_queue(self) -> bool:
        """Alias used by callers that report the completed transition."""
        return self.queued

    @property
    def fence_revoked(self) -> bool:
        """True when the previous execution right cannot be reused."""
        return self.fence > self.previous_fence

    @property
    def previous_fence_invalid(self) -> bool:
        """Alias for the revoked fence reported by the guard."""
        return self.fence_revoked

    @property
    def lease_revoked(self) -> bool:
        """True when every lease column is cleared and the expiry is zero."""
        return (
            self.lease_id is None
            and self.lease_tab_id is None
            and self.lease_boot_id is None
            and self.lease_expires_at == 0.0
        )

    @property
    def released_attempts(self) -> int:
        """The number of running attempts moved to the abandoned state."""
        return len(self.released_attempt_ids)

    @property
    def attempt_id(self) -> str | None:
        """The first detached attempt, or ``None`` when none was running."""
        if not self.released_attempt_ids:
            return None
        return self.released_attempt_ids[0]

    @property
    def status_text(self) -> str:
        """The persisted status value for text-oriented consumers."""
        return self.status.value


__all__ = ["NodeSnapshot"]
