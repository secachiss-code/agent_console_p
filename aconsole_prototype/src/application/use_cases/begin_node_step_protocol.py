"""Ports used by the H20 open-step command."""

from __future__ import annotations

from typing import Protocol

from application.context.step_context_shaper import StepContextInputs
from application.use_cases.begin_node_step_dto import OpenStep
from application.use_cases.claim_node import Principal


class BeginNodeStepUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may read."""
        ...

    async def open_step(
        self,
        node_id: str,
        attempt_id: str,
        fence: int,
        tab_id: str,
        boot_id: str | None,
        now: float,
    ) -> OpenStep:
        """Verify the current attempt and live lease, then return their cursor."""
        ...


class StepContextSource(Protocol):
    """Build the I13 inputs for one already-verified open step."""

    async def inputs_for(self, step: OpenStep) -> StepContextInputs:
        """Return the scoped source, lease, and pinned inputs of ``step``."""
        ...


__all__ = ["BeginNodeStepUnitOfWork", "Principal", "StepContextSource"]
