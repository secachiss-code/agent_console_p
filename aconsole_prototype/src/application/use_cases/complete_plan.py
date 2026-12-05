"""Complete a frozen plan only after every required obligation is satisfied.

``CompletePlan`` is the application boundary for H15. It checks the confirmed
principal, the project scope, the plan identity, and the expected revision
before any writer call. The scoped unit of work then reloads the frozen graph
inside the project writer transaction, rechecks the required L1 nodes and their
live leases, and calls :meth:`PlanTopology.complete` only when the domain
predicates hold.

A live lease or an unfinished required node refuses the command and leaves the
stored phase unchanged. The terminal phase and the durable completion audit are
written in one commit. A repeated command returns ``COMPLETED`` from the stored
audit without issuing a second receipt.
"""

from __future__ import annotations

from typing import final

from application.use_cases.complete_plan_protocol import (
    CompletePlanUnitOfWork,
    PlanPhase,
    Principal,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class CompletePlan:
    """Validate one completion request, then let the scoped writer commit it."""

    def __init__(self, uow: CompletePlanUnitOfWork) -> None:
        self._uow: CompletePlanUnitOfWork = uow

    async def complete(
        self,
        principal: Principal,
        plan_id: str,
        expected_revision: int,
    ) -> PlanPhase:
        """Complete ``plan_id`` and return its committed terminal phase."""
        safe_plan_id = _validated_plan_id(plan_id)
        safe_revision = _validated_revision(expected_revision)
        _authorize_project(principal, self._uow.project_id)
        return await self._uow.complete(safe_plan_id, safe_revision)

    async def execute(
        self,
        principal: Principal,
        plan_id: str,
        expected_revision: int,
    ) -> PlanPhase:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.complete(principal, plan_id, expected_revision)

    async def complete_plan(
        self,
        principal: Principal,
        plan_id: str,
        expected_revision: int,
    ) -> PlanPhase:
        """Alias matching the target-file command name."""
        return await self.complete(principal, plan_id, expected_revision)


async def complete(
    principal: Principal,
    plan_id: str,
    expected_revision: int,
    *,
    uow: CompletePlanUnitOfWork,
) -> PlanPhase:
    """Module-level form of :meth:`CompletePlan.complete`."""
    return await CompletePlan(uow).complete(principal, plan_id, expected_revision)


async def complete_plan(
    principal: Principal,
    plan_id: str,
    expected_revision: int,
    *,
    uow: CompletePlanUnitOfWork,
) -> PlanPhase:
    """Module-level alias matching the target-file command name."""
    return await complete(
        principal,
        plan_id,
        expected_revision,
        uow=uow,
    )


def _validated_plan_id(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid("plan_id must be a non-empty string", check="plan_id")
    return value


def _validated_revision(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(
            "expected_revision must be a non-negative integer",
            check="expected_revision",
        )
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot complete a plan in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "CompletePlan",
    "CompletePlanUnitOfWork",
    "PlanPhase",
    "Principal",
    "complete",
    "complete_plan",
]
