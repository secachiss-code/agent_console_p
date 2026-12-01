"""Abort a plan by operator command through the project unit of work.

``AbortPlan`` is the application boundary for H16. It checks the confirmed
principal, the project scope, and the HUMAN actor before any writer call. The
scoped unit of work loads the plan, lets :meth:`PlanTopology.abort` move the
phase FSM, and revokes every live claim in the same writer transaction: active
nodes become ``CANCELLED`` with a cleared lease and an advanced fence, and
their running attempts become ``ABANDONED``. A stale heartbeat or a late L2
step therefore no longer matches the stored row.

The optional publisher runs only after the writer committed, so an external
cancellation never observes a plan that is still ``FROZEN``. A repeat abort of
an already aborted plan changes nothing and does not publish a second audit.
"""

from __future__ import annotations

from typing import final

from application.use_cases.abort_plan_dto import AbortedPlan, PlanPhase
from application.use_cases.abort_plan_protocol import (
    AbortPlanPublisher,
    AbortPlanUnitOfWork,
    Principal,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole


@final
class AbortPlan:
    """Validate one operator abort, then let the scoped writer commit it."""

    def __init__(
        self,
        uow: AbortPlanUnitOfWork,
        publisher: AbortPlanPublisher | None = None,
    ) -> None:
        self._uow: AbortPlanUnitOfWork = uow
        self._publisher: AbortPlanPublisher | None = publisher

    async def execute(self, principal: Principal, plan_id: str) -> PlanPhase:
        """Abort ``plan_id`` for ``principal`` and return its committed phase."""
        safe_plan_id = _validated_plan_id(plan_id)
        _authorize_project(principal, self._uow.project_id)
        actor = _confirmed_actor(principal)
        aborted = await self._uow.abort(safe_plan_id, actor)
        if aborted.changed and self._publisher is not None:
            await self._publisher.plan_aborted(aborted)
        return aborted.phase


def _validated_plan_id(plan_id: str) -> str:
    if not plan_id or "\x00" in plan_id:
        raise _invalid("plan_id must be a non-empty string", check="plan_id")
    return plan_id


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot abort a plan in project {project_id}",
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
            message="plan abort requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can abort plan",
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
    "AbortPlan",
    "AbortPlanPublisher",
    "AbortPlanUnitOfWork",
    "AbortedPlan",
    "Principal",
    "PlanPhase",
]
