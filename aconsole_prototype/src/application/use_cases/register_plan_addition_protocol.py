"""Ports used by the H10 frozen-plan extension."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.plan_addition_dto import AdditionReceipt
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


class RegisterPlanAdditionUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def register_manual_addition(
        self,
        plan_id: str,
        actor: ActorRole,
        count: int,
    ) -> AdditionReceipt:
        """Apply and persist one frozen-plan growth in a writer transaction."""
        ...


__all__ = ["Principal", "RegisterPlanAdditionUnitOfWork"]
