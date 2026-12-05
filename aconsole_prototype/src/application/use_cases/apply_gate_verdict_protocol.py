"""Ports used by the H25 gate-verdict application."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.apply_gate_verdict_dto import VerdictApplication
from application.use_cases.enqueue_gate_blast import GateReceipt


class GateVerdictUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def apply_gate_verdict(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        """Recheck and commit one verdict in a single writer transaction."""
        ...


__all__ = ["GateVerdictUnitOfWork"]
