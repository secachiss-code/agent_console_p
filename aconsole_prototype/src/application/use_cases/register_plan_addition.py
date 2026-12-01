"""Record one manual extension of an already frozen plan.

``RegisterPlanAddition`` is the application boundary for H10. It checks the
confirmed principal, the positive node count, and the HUMAN actor before any
writer call. The scoped unit of work loads the frozen topology, lets
:meth:`PlanTopology.register_manual_addition` enforce the baseline growth cap,
and persists the updated counter in the same transaction. A rejected addition
raises before the counter moves, so the writer rolls back without a
half-applied graph extension.

A replacement node is handled by the separate H07 path: the domain flag does
not spend the growth budget, and this use case never sets it.
"""

from __future__ import annotations

from typing import final

from application.use_cases.plan_addition_dto import AdditionReceipt
from application.use_cases.register_plan_addition_protocol import (
    Principal,
    RegisterPlanAdditionUnitOfWork,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole


@final
class RegisterPlanAddition:
    """Validate one frozen-plan extension, then let the writer commit it."""

    def __init__(self, uow: RegisterPlanAdditionUnitOfWork) -> None:
        self._uow: RegisterPlanAdditionUnitOfWork = uow

    async def execute(
        self,
        principal: Principal,
        plan_id: str,
        count: int,
    ) -> AdditionReceipt:
        """Add ``count`` nodes to ``plan_id`` while its frozen cap allows it."""
        safe_plan_id = _validated_plan_id(plan_id)
        _authorize_project(principal, self._uow.project_id)
        actor = _confirmed_actor(principal)
        safe_count = _validated_count(count)
        return await self._uow.register_manual_addition(safe_plan_id, actor, safe_count)


def _validated_plan_id(plan_id: str) -> str:
    if not plan_id or "\x00" in plan_id:
        raise _invalid("plan_id must be a non-empty string", check="plan_id")
    return plan_id


def _validated_count(count: object) -> int:
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise _invalid("count must be a positive integer", check="count")
    return count


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot extend a plan in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _confirmed_actor(principal: Principal) -> ActorRole:
    raw: object = getattr(principal, "actor", None)
    try:
        actor = ActorRole(raw)
    except TypeError, ValueError:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="plan extension requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can extend a frozen plan",
            details={"check": "actor", "actor": actor.value},
        )
    return actor


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "AdditionReceipt",
    "Principal",
    "RegisterPlanAddition",
    "RegisterPlanAdditionUnitOfWork",
]
