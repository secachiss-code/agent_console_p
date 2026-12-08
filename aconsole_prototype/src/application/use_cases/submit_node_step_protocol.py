"""Ports used by the H05 idempotent L2 step submission."""

from __future__ import annotations

from typing import Protocol

from application.interfaces.outbound.step_receipt_dto import StepReceipt
from application.use_cases.claim_node import Principal
from application.use_cases.heartbeat_node_protocol import Clock
from application.use_cases.submit_node_step_dto import StepSubmission


class SubmitNodeStepUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def find_step_by_request(
        self,
        attempt_id: str,
        request_id: str,
    ) -> StepReceipt | None:
        """Return the committed receipt for ``request_id``, if any."""
        ...

    async def submit_step(
        self,
        attempt_id: str,
        fence: int,
        request_id: str,
        request_digest: str,
        submission: StepSubmission,
        tab_id: str,
        boot_id: str | None,
        now: float,
    ) -> StepReceipt:
        """Replay or commit one L2 block in a single writer transaction."""
        ...


__all__ = ["Clock", "Principal", "StepReceipt", "SubmitNodeStepUnitOfWork"]
