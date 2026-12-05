"""Persist one L2 step block idempotently through the project writer.

``SubmitNodeStep`` is the application boundary for H05. It checks the
authenticated project, the tab and boot that own the lease, and the request
identities before the writer is called. The scoped unit of work looks up the
durable request digest before any cursor or fence check, so an identical retry
after a restart returns its first receipt and a different digest under the same
request id is refused without a second block. A new request reloads the current
attempt and plan node inside the writer, verifies the live fence and lease,
records the next cursor step, and stores the block with the replay outcome in
one transaction through D20.
"""

from __future__ import annotations

import time
from typing import final

from application.use_cases.claim_node import Principal
from application.use_cases.submit_node_step_dto import StepSubmission
from application.use_cases.submit_node_step_payload import step_request_digest
from application.use_cases.submit_node_step_protocol import (
    Clock,
    StepReceipt,
    SubmitNodeStepUnitOfWork,
)
from application.use_cases.submit_node_step_validation import (
    authorize_project,
    lease_owner,
    validated_attempt_id,
    validated_fence,
    validated_request_id,
    validated_submission,
)


class _SystemClock:
    """Default lease clock on the persisted epoch-second scale."""

    def monotonic(self) -> float:
        return time.time()


@final
class SubmitNodeStep:
    """Validate one step submission, then replay or append it in the writer."""

    def __init__(
        self,
        uow: SubmitNodeStepUnitOfWork,
        clock: Clock | None = None,
    ) -> None:
        self._uow: SubmitNodeStepUnitOfWork = uow
        self._clock: Clock = _SystemClock() if clock is None else clock

    async def submit(
        self,
        principal: Principal,
        attempt_id: str,
        fence: int,
        request_id: str,
        body: StepSubmission,
    ) -> StepReceipt:
        """Return the stored receipt or commit one next L2 block."""
        safe_attempt = validated_attempt_id(attempt_id)
        safe_fence = validated_fence(fence)
        safe_request = validated_request_id(request_id)
        submission = validated_submission(body)
        authorize_project(principal, self._uow.project_id)
        tab_id, boot_id = lease_owner(principal)
        digest = step_request_digest(submission)
        return await self._uow.submit_step(
            safe_attempt,
            safe_fence,
            safe_request,
            digest,
            submission,
            tab_id,
            boot_id,
            self._clock.monotonic(),
        )

    async def execute(
        self,
        principal: Principal,
        attempt_id: str,
        fence: int,
        request_id: str,
        body: StepSubmission,
    ) -> StepReceipt:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.submit(principal, attempt_id, fence, request_id, body)


async def submit(
    principal: Principal,
    attempt_id: str,
    fence: int,
    request_id: str,
    body: StepSubmission,
    *,
    uow: SubmitNodeStepUnitOfWork,
    clock: Clock | None = None,
) -> StepReceipt:
    """Module-level form of :meth:`SubmitNodeStep.submit`."""
    return await SubmitNodeStep(uow, clock).submit(
        principal,
        attempt_id,
        fence,
        request_id,
        body,
    )


__all__ = [
    "Clock",
    "Principal",
    "StepReceipt",
    "StepSubmission",
    "SubmitNodeStep",
    "SubmitNodeStepUnitOfWork",
    "step_request_digest",
    "submit",
]
