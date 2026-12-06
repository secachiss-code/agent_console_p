"""Ports used by the H21 unfinished-step reset command."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.begin_node_step_dto import OpenStep, StepContext
from domain.enums.domain_enums import L2StepCursor


class ResetNodeStepUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may reset."""
        ...

    async def reset_open_step(
        self,
        attempt_id: str,
        cursor: L2StepCursor,
        fence: int,
    ) -> OpenStep | StepContext:
        """Revalidate the open cursor and discard only its transient context."""
        ...


__all__ = ["ResetNodeStepUnitOfWork"]
