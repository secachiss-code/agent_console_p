"""Fence, attempt, node, and job checks for the H25 writer."""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.job import Job
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, JobKind, NodeStatus
from infrastructure.persistence.node_verdict_errors import missing
from infrastructure.persistence.node_verdict_load import AttemptRow

_ACTIVE_NODE = NodeStatus.IN_PROGRESS


def require_fence(node: PlanNode, fence: int) -> None:
    """Refuse a receipt presented under any fence except the live one."""
    if fence == node.fence:
        return
    raise AconsoleError(
        code=ErrorCode.LEASE_STALE_FENCE,
        category=ErrorCategory.SECURITY,
        message=f"Stale fence token: expected {node.fence}, got {fence}",
        hint="Apply only the receipt issued for the current claim",
        details={
            "check": "fence",
            "node_id": node.node_id,
            "expected": node.fence,
            "received": fence,
        },
    )


def require_attempt(attempt: AttemptRow, node: PlanNode) -> None:
    """Require the offered attempt to be this node's running current attempt."""
    if attempt.node_id != node.node_id:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"Attempt '{attempt.attempt_id}' does not belong to this node",
            details={
                "check": "attempt_scope",
                "attempt_id": attempt.attempt_id,
                "node_id": node.node_id,
                "attempt_node_id": attempt.node_id,
            },
        )
    if attempt.attempt_no != node.attempts_used:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Attempt '{attempt.attempt_id}' is not current for node '{node.node_key}'",
            hint="Apply the verdict only to the attempt created by the live claim",
            details={
                "check": "current_attempt",
                "attempt_id": attempt.attempt_id,
                "attempt_no": attempt.attempt_no,
                "attempts_used": node.attempts_used,
            },
        )
    if attempt.status is not AttemptStatus.RUNNING:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Attempt '{attempt.attempt_id}' is not running",
            hint="A terminal attempt cannot accept another gate verdict",
            details={
                "check": "attempt_status",
                "attempt_id": attempt.attempt_id,
                "status": attempt.status.value,
            },
        )


def require_node_status(node: PlanNode) -> None:
    """Only an in-progress node can accept a new gate verdict."""
    if node.status is _ACTIVE_NODE:
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Cannot apply a gate verdict in status '{node.status.value}'",
        hint="Only an in-progress node has an open gate verdict",
        details={
            "check": "status",
            "node_id": node.node_id,
            "status": node.status.value,
        },
    )


def require_job(job: Job | None, job_id: str) -> Job:
    """Require a Gate Blast row with the offered id."""
    if job is None or job.job_id != job_id or job.kind is not JobKind.GATE_BLAST:
        missing("gate job", job_id, "job_scope")
    return job


__all__ = [
    "require_attempt",
    "require_fence",
    "require_job",
    "require_node_status",
]
