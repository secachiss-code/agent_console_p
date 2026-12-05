"""Value objects returned by the H08 boot recovery.

The summary is the only result the startup path needs: how many running rows
were inspected, how many were moved to ``ABANDONED``, and which exact attempts
and nodes changed. Receipts, operation replays, and the live leases of the
current boot are deliberately absent because recovery never touches them.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import AttemptStatus, NodeStatus


@dataclass(frozen=True, slots=True)
class AbandonedAttempt:
    """One running attempt from a previous boot that was ended by recovery."""

    attempt_id: str
    node_id: str
    node_key: str
    attempt_no: int
    lease_id: str | None
    previous_boot_id: str | None
    node_status: NodeStatus
    status: AttemptStatus = AttemptStatus.ABANDONED
    abandoned_at_epoch_ms: int = 0

    @property
    def boot_id(self) -> str | None:
        """Alias for the lease boot that owned this attempt."""
        return self.previous_boot_id

    @property
    def lease_boot_id(self) -> str | None:
        """Alias matching the stored plan-node column."""
        return self.previous_boot_id


@dataclass(frozen=True, slots=True)
class RecoverySummary:
    """The committed result of one boot reconciliation."""

    project_id: str
    boot_id: str
    scanned: int
    abandoned: int
    attempts: tuple[AbandonedAttempt, ...] = ()
    recovered_at_epoch_ms: int = 0

    @property
    def changed(self) -> bool:
        """True only when at least one running attempt moved to abandoned."""
        return self.abandoned > 0

    @property
    def created(self) -> bool:
        """Alias used by callers that model recovery as a create operation."""
        return self.changed

    @property
    def examined(self) -> int:
        """Alias for the number of running rows inspected in this boot."""
        return self.scanned

    @property
    def considered(self) -> int:
        """Alias for :attr:`scanned` used by scheduler diagnostics."""
        return self.scanned

    @property
    def count(self) -> int:
        """Alias for the number of attempts ended by this recovery."""
        return self.abandoned

    @property
    def abandoned_count(self) -> int:
        """Alias for :attr:`abandoned`."""
        return self.abandoned

    @property
    def abandoned_attempts(self) -> int:
        """Alias for the number of ended attempts."""
        return self.abandoned

    @property
    def expired(self) -> int:
        """Alias for attempts whose stale lease was revoked."""
        return self.abandoned

    @property
    def recovered(self) -> int:
        """Alias for the number of attempts recovered at boot."""
        return self.abandoned

    @property
    def recovered_count(self) -> int:
        """Alias for :attr:`recovered`."""
        return self.abandoned

    @property
    def attempt_ids(self) -> tuple[str, ...]:
        """Stable ids of the abandoned attempts in discovery order."""
        return tuple(attempt.attempt_id for attempt in self.attempts)

    @property
    def abandoned_attempt_ids(self) -> tuple[str, ...]:
        """Alias for :attr:`attempt_ids`."""
        return self.attempt_ids

    @property
    def node_ids(self) -> tuple[str, ...]:
        """Stable ids of the nodes returned to the queue, without duplicates."""
        return tuple(dict.fromkeys(attempt.node_id for attempt in self.attempts))

    @property
    def recovered_node_ids(self) -> tuple[str, ...]:
        """Alias for :attr:`node_ids`."""
        return self.node_ids

    @property
    def current_boot_id(self) -> str:
        """Alias for the boot that owns the surviving leases."""
        return self.boot_id

    def __len__(self) -> int:
        return self.abandoned


__all__ = ["AbandonedAttempt", "RecoverySummary"]
