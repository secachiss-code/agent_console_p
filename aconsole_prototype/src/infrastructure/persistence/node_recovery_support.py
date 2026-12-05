"""Guard and receipt helpers for the H06 manual accepted recovery."""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from application.use_cases.recover_node_dto import RecoveryReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.node_sql import SELECT_NODE_PLAN_SCOPE
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_repository import load_plan

_ELIGIBLE_STATUSES = (NodeStatus.BLOCKED, NodeStatus.FAILED)


def load_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
) -> tuple[PlanAggregate, PlanNode]:
    """Resolve one node inside this project and load its plan graph."""
    row = one(connection, SELECT_NODE_PLAN_SCOPE, (node_id, project_id))
    if row is None:
        missing("plan node", node_id, "node_scope")
    plan_id = text(row[0], "plan_id")
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        missing("plan", plan_id, "plan_scope")
    node = plan.by_id(node_id)
    if node is None:
        missing("plan node", node_id, "node_scope")
    return plan, node


def require_eligible(node: PlanNode) -> None:
    """Refuse everything except a blocked or failed node with a spent budget."""
    if node.status not in _ELIGIBLE_STATUSES:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"acceptCommit forbidden in status {node.status.value}",
            hint="Only a blocked or failed node may be accepted manually",
            details={
                "check": "status",
                "node_id": node.node_id,
                "status": node.status.value,
            },
        )
    if node.attempts_used < node.max_attempts:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=(
                f"Node '{node.node_key}' still has attempt budget "
                f"({node.attempts_used}/{node.max_attempts})"
            ),
            hint="Manual acceptance is only available after the attempt budget is exhausted",
            details={
                "check": "attempts",
                "node_id": node.node_id,
                "attempts_used": node.attempts_used,
                "max_attempts": node.max_attempts,
            },
        )


def receipt(
    plan: PlanAggregate,
    node: PlanNode,
    accepted_at_epoch_ms: int,
    *,
    replayed: bool = False,
) -> RecoveryReceipt:
    """Build the public receipt from the committed node row."""
    oid, report_ref = evidence(node)
    return RecoveryReceipt(
        node_id=node.node_id,
        plan_id=plan.plan_id,
        node_key=node.node_key,
        status=node.status,
        commit_oid=oid,
        report_ref=report_ref,
        attempts_used=node.attempts_used,
        max_attempts=node.max_attempts,
        version=node.version,
        accepted_at_epoch_ms=accepted_at_epoch_ms,
        replayed=replayed,
    )


def same_evidence(node: PlanNode, commit_oid: str, report_ref: str) -> bool:
    """Return True when the node already stores exactly this evidence."""
    return node.accepted_commit_oid == commit_oid and node.accepted_report_ref == report_ref


def evidence(node: PlanNode) -> tuple[str, str]:
    """Return the stored accepted evidence or reject a corrupt row."""
    commit_oid = node.accepted_commit_oid
    report_ref = node.accepted_report_ref
    if commit_oid is None or report_ref is None:
        raise sqlite3.IntegrityError("accepted node is missing its evidence")
    return commit_oid, report_ref


def evidence_conflict(node_id: str) -> NoReturn:
    """Refuse new evidence for a node that has an accepted recovery."""
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Node '{node_id}' was already recovered with different evidence",
        hint="Repeat the original commit OID and report reference",
        details={"check": "accepted_evidence", "node_id": node_id},
    )


def role_forbidden() -> NoReturn:
    """Refuse a direct non-HUMAN writer call."""
    raise AconsoleError(
        code=ErrorCode.ROLE_FORBIDDEN,
        category=ErrorCategory.SECURITY,
        message="Only HUMAN operator can accept a commit",
        details={"check": "actor"},
    )


def missing(kind: str, identifier: str, check: str) -> NoReturn:
    """Raise the canonical not-found refusal."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"{kind} '{identifier}' was not found in this project",
        details={"check": check, check: identifier},
    )


def text(value: object, field: str) -> str:
    """Read one stored identifier."""
    if not isinstance(value, str) or not value:
        raise sqlite3.IntegrityError(f"{field} must be non-empty text")
    return value


__all__ = [
    "evidence",
    "evidence_conflict",
    "load_node",
    "missing",
    "receipt",
    "require_eligible",
    "role_forbidden",
    "same_evidence",
    "text",
]
