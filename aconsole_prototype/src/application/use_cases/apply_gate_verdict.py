"""Attach one gate receipt to the current attempt of one plan node.

``ApplyGateVerdict`` is the application boundary for H25. It validates the
command shape, checks the receipt project, and then delegates to the scoped
writer. The writer reloads the node, the attempt, the gate job, and the stored
job document inside one transaction.

A new application requires all of the following:

* the node belongs to the writer's project and is still IN_PROGRESS;
* ``attempt_id`` is the attempt numbered by ``attempts_used`` and is running;
* ``fence`` is the node's live fence;
* the job exists, is a Gate Blast, and is terminal for the offered verdict;
* the receipt belongs to that job and project;
* the receipt state hash matches the verified tree recorded with the job.

The domain transition is :meth:`PlanNode.handle_blast_verdict`. The attempt is
closed in the same commit and the verified OID from I15 is stored as its
checkpoint. The replay row is keyed by project, node, attempt, and receipt, so
an exact repeat returns the first result without a second transition.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import TypeGuard, final

from application.use_cases.apply_gate_verdict_dto import VerdictApplication
from application.use_cases.apply_gate_verdict_protocol import GateVerdictUnitOfWork
from application.use_cases.apply_gate_verdict_validation import (
    authorize_receipt,
    validated_fence,
    validated_identifier,
    validated_receipt,
)
from application.use_cases.enqueue_gate_blast import GateReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class ApplyGateVerdict:
    """Validate one verdict command, then let the scoped writer commit it."""

    def __init__(self, uow: GateVerdictUnitOfWork) -> None:
        self._uow: GateVerdictUnitOfWork = uow

    async def apply(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        """Attach ``receipt`` to ``attempt_id`` and report the committed state."""
        safe_job = validated_identifier(job_id, "job_id")
        safe_node = validated_identifier(node_id, "node_id")
        safe_attempt = validated_identifier(attempt_id, "attempt_id")
        safe_fence = validated_fence(fence)
        safe_receipt = validated_receipt(receipt)
        authorize_receipt(self._uow.project_id, safe_receipt)
        return await self._write(
            safe_job,
            safe_node,
            safe_attempt,
            safe_fence,
            safe_receipt,
        )

    async def execute(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.apply(job_id, node_id, attempt_id, fence, receipt)

    async def apply_verdict(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        """Alias matching the target-file command name."""
        return await self.apply(job_id, node_id, attempt_id, fence, receipt)

    async def _write(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        method: object = getattr(self._uow, "apply_gate_verdict", None)
        if not _writer_call(method):
            method = getattr(self._uow, "apply_verdict", None)
        if not _writer_call(method):
            raise _unsupported_writer()
        result: object = method(job_id, node_id, attempt_id, fence, receipt)
        if _awaitable(result):
            result = await result
        if not isinstance(result, VerdictApplication):
            raise _unsupported_writer()
        return result


async def apply_verdict(
    job_id: str,
    node_id: str,
    attempt_id: str,
    fence: int,
    receipt: GateReceipt,
    *,
    uow: GateVerdictUnitOfWork,
) -> VerdictApplication:
    """Module-level form of :meth:`ApplyGateVerdict.apply`."""
    return await ApplyGateVerdict(uow).apply(
        job_id,
        node_id,
        attempt_id,
        fence,
        receipt,
    )


def _writer_call(value: object) -> TypeGuard[Callable[..., object]]:
    """Narrow a bound unit-of-work method to a typed callable."""
    return callable(value)


def _awaitable(value: object) -> TypeGuard[Awaitable[object]]:
    """Narrow one writer result to a typed awaitable."""
    return inspect.isawaitable(value)


def _unsupported_writer() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="gate verdict writer is not available",
        hint="Bind H25 to the project plan unit of work",
        details={"check": "writer"},
    )


__all__ = [
    "ApplyGateVerdict",
    "GateReceipt",
    "GateVerdictUnitOfWork",
    "VerdictApplication",
    "apply_verdict",
]
