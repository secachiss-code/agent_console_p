"""Ports used by the H16 operator abort."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.abort_plan_dto import AbortedPlan
from domain.enums.domain_enums import ActorRole


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def actor(self) -> ActorRole:
        """The effective domain role of the caller."""
        ...


class AbortPlanUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def abort(self, plan_id: str, actor: ActorRole) -> AbortedPlan:
        """Abort the plan and revoke its live execution rights in one commit."""
        ...


class AbortPlanPublisher(Protocol):
    """A post-commit port for state publication and external cancellation."""

    async def plan_aborted(self, plan: AbortedPlan) -> None:
        """Publish one committed abort and stop work outside the database."""
        ...


__all__ = ["AbortPlanPublisher", "AbortPlanUnitOfWork", "Principal"]
