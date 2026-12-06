"""Reset only the unfinished L2 step of one live attempt (H21).

``ResetNodeStep`` is the application boundary of the reset command. It checks
the authenticated project, the attempt identity, the requested cursor, and the
fence before the scoped writer is called. The writer revalidates the current
running attempt, the derived cursor, and the live lease, then returns the same
snapshot that begin serves at that cursor.

Only the transient open-step context is discarded. Committed D20 blocks and
their durable H05 replay receipts are never deleted or rewritten, so a new
begin after the reset returns the same cursor, the same next sequence, and the
same open-step key.
"""

from __future__ import annotations

from typing import final

from application.context.step_context_shaper import StepContextShaper
from application.use_cases.begin_node_step_dto import OpenStep, StepContext
from application.use_cases.begin_node_step_payload import open_step_digest
from application.use_cases.begin_node_step_protocol import (
    Principal,
    StepContextSource,
)
from application.use_cases.begin_node_step_source import SnapshotContextSource
from application.use_cases.reset_node_step_protocol import ResetNodeStepUnitOfWork
from application.use_cases.reset_node_step_validation import (
    StepCursor,
    authorize_project,
    validated_attempt_id,
    validated_cursor,
    validated_fence,
)


@final
class ResetNodeStep:
    """Validate one reset request, then re-shape the still-current step."""

    def __init__(
        self,
        uow: ResetNodeStepUnitOfWork,
        *,
        source: StepContextSource | None = None,
        shaper: StepContextShaper | None = None,
    ) -> None:
        self._uow: ResetNodeStepUnitOfWork = uow
        self._source: StepContextSource = SnapshotContextSource() if source is None else source
        self._shaper: StepContextShaper = StepContextShaper() if shaper is None else shaper

    async def reset_open_step(
        self,
        principal: Principal,
        attempt_id: str,
        cursor: StepCursor,
        fence: int,
    ) -> StepContext:
        """Reset the open step and return its still-current context."""
        safe_attempt = validated_attempt_id(attempt_id)
        safe_cursor = validated_cursor(cursor)
        safe_fence = validated_fence(fence)
        authorize_project(principal, self._uow.project_id)
        step = await self._uow.reset_open_step(safe_attempt, safe_cursor, safe_fence)
        return await self._shape(step)

    async def reset(
        self,
        principal: Principal,
        attempt_id: str,
        cursor: StepCursor,
        fence: int,
    ) -> StepContext:
        """Alias matching the short command name."""
        return await self.reset_open_step(principal, attempt_id, cursor, fence)

    async def execute(
        self,
        principal: Principal,
        attempt_id: str,
        cursor: StepCursor,
        fence: int,
    ) -> StepContext:
        """Alias used by command bindings that expose one ``execute`` method."""
        return await self.reset_open_step(principal, attempt_id, cursor, fence)

    async def _shape(self, step: OpenStep | StepContext) -> StepContext:
        if isinstance(step, StepContext):
            return step
        key = open_step_digest(step.attempt_id, step.cursor, step.lease.fence)
        inputs = await self._source.inputs_for(step)
        shaped = self._shaper.shape(inputs)
        return StepContext(
            node_id=step.node_id,
            attempt_id=step.attempt_id,
            lease_id=step.lease.lease_id,
            fence=step.lease.fence,
            revision=step.revision,
            cursor=step.cursor,
            next_seq=step.next_seq,
            open_step_key=key,
            context=shaped,
        )


async def reset_open_step(
    principal: Principal,
    attempt_id: str,
    cursor: StepCursor,
    fence: int,
    *,
    uow: ResetNodeStepUnitOfWork,
    source: StepContextSource | None = None,
    shaper: StepContextShaper | None = None,
) -> StepContext:
    """Module-level form of :meth:`ResetNodeStep.reset_open_step`."""
    return await ResetNodeStep(uow, source=source, shaper=shaper).reset_open_step(
        principal,
        attempt_id,
        cursor,
        fence,
    )


async def reset(
    principal: Principal,
    attempt_id: str,
    cursor: StepCursor,
    fence: int,
    *,
    uow: ResetNodeStepUnitOfWork,
    source: StepContextSource | None = None,
    shaper: StepContextShaper | None = None,
) -> StepContext:
    """Module-level alias matching the short command name."""
    return await reset_open_step(
        principal,
        attempt_id,
        cursor,
        fence,
        uow=uow,
        source=source,
        shaper=shaper,
    )


__all__ = [
    "Principal",
    "ResetNodeStep",
    "ResetNodeStepUnitOfWork",
    "StepContext",
    "StepContextSource",
    "StepCursor",
    "reset",
    "reset_open_step",
]
