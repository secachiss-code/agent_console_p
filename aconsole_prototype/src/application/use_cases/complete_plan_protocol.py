"""Ports used by the H15 plan completion."""

from __future__ import annotations

from typing import Protocol

from domain.enums.domain_enums import TopologyPhase

type PlanPhase = TopologyPhase


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...


class CompletePlanUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def complete(self, plan_id: str, expected_revision: int) -> PlanPhase:
        """Recheck obligations and commit the terminal phase plus its audit."""
        ...


__all__ = ["CompletePlanUnitOfWork", "PlanPhase", "Principal"]
