"""Ports used by the H04 live-lease heartbeat."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.claim_node import LeaseReceipt, Principal


class Clock(Protocol):
    """The lease timeline shared by claim and heartbeat.

    The persisted lease expiry is epoch seconds, so the production clock
    returns ``time.time``. Tests inject a fake clock with the same scale.
    """

    def monotonic(self) -> float:
        """Return the current lease time in seconds."""
        ...


class HeartbeatNodeUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def compare_and_set_heartbeat(
        self,
        node_id: str,
        fence: int,
        tab_id: str,
        boot_id: str | None,
        now: float,
    ) -> LeaseReceipt:
        """Recheck and extend one live lease in a single writer transaction."""
        ...


__all__ = [
    "Clock",
    "HeartbeatNodeUnitOfWork",
    "LeaseReceipt",
    "Principal",
]
