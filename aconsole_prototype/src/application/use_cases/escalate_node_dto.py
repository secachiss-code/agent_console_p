"""Value objects exchanged by the H22 blocked-work escalation.

An escalation is only an inbox note: it records that one attempt needs the
operator and leaves the node, its attempts, and its recovery options untouched.
The stable identity is derived from the project, node, attempt, and reason, so
two identical signals resolve to one ``InboxItem``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from domain.enums.domain_enums import AttemptStatus, EscalationReason, NodeStatus


@dataclass(frozen=True, slots=True)
class InboxItem:
    """One durable operator request written by an escalation."""

    inbox_id: str
    plan_id: str
    node_id: str
    attempt_id: str
    kind: str
    message: str
    reason: EscalationReason | str
    node_status: NodeStatus
    attempt_status: AttemptStatus
    resolved: bool
    created_at_epoch_ms: int
    node_key: str = ""
    attempt_no: int = 0
    replayed: bool = field(default=False, compare=False)

    @property
    def id(self) -> str:
        """Alias matching command handlers that spell the inbox key ``id``."""
        return self.inbox_id

    @property
    def created(self) -> bool:
        """True only for the first signal that wrote the inbox row."""
        return not self.replayed

    @property
    def deduplicated(self) -> bool:
        """True when a repeated signal returned the stored row."""
        return self.replayed

    @property
    def status(self) -> NodeStatus:
        """The unchanged node status, still available to H06/H07 recovery."""
        return self.node_status

    @property
    def attempt_state(self) -> AttemptStatus:
        """The unchanged attempt status of this escalation."""
        return self.attempt_status

    @property
    def kind_text(self) -> str:
        """The persisted ``plan_inbox.kind`` value."""
        return self.kind

    @property
    def reason_text(self) -> str:
        """The canonical reason value used in the stable inbox key."""
        if isinstance(self.reason, EscalationReason):
            return self.reason.value
        return self.reason


__all__ = ["InboxItem"]
