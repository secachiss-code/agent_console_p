from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole, NodeStatus


@dataclass(slots=True)
class PlanNode:
    node_id: str
    plan_id: str
    node_key: str
    level: int
    paths: tuple[str, ...]
    artifact_paths: tuple[str, ...] = ()
    status: NodeStatus = NodeStatus.PENDING
    review_required: bool = False
    max_attempts: int = 4
    attempts_used: int = 0
    priority: float = 0.0
    lease_id: str | None = None
    fence: int = 0
    lease_tab_id: str | None = None
    lease_expires_at: float = 0.0
    accepted_commit_oid: str | None = None
    accepted_report_ref: str | None = None
    superseded_by_node_id: str | None = None
    model_override: str | None = None
    parent_node_id: str | None = None
    title: str = ""
    description: str = ""
    invariants: str | None = None
    gate_profile: Mapping[str, Sequence[str]] | None = None
    created_at_epoch_ms: int = 0
    updated_at_epoch_ms: int = 0
    version: int = 0
    lease_boot_id: str | None = None

    @property
    def id(self) -> str:
        return self.node_id

    @property
    def key(self) -> str:
        return self.node_key

    @property
    def parent_id(self) -> str | None:
        return self.parent_node_id

    def claim(self, tab_id: str, lease_id: str, ttl_seconds: float = 900.0) -> int:
        if self.status != NodeStatus.PENDING:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot claim node '{self.node_key}' in status '{self.status.value}'",
            )
        if self.attempts_used >= self.max_attempts:
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message=f"Node '{self.node_key}' exhausted {self.max_attempts} attempts",
                hint="Operator must resolve via acceptCommit or replaceNode",
            )
        self.fence += 1
        self.attempts_used += 1
        self.lease_id = lease_id
        self.lease_tab_id = tab_id
        self.lease_expires_at = time.time() + ttl_seconds
        self.status = NodeStatus.IN_PROGRESS
        return self.fence

    def assert_active_lease(self, fence: int, now_s: float | None = None) -> None:
        now = time.time() if now_s is None else now_s
        if self.status not in (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING):
            raise AconsoleError(
                code=ErrorCode.LEASE_EXPIRED,
                category=ErrorCategory.SECURITY,
                message="Node has no active lease",
            )
        if fence != self.fence:
            raise AconsoleError(
                code=ErrorCode.LEASE_STALE_FENCE,
                category=ErrorCategory.SECURITY,
                message=f"Stale fence token: expected {self.fence}, got {fence}",
            )
        if now > self.lease_expires_at:
            raise AconsoleError(
                code=ErrorCode.LEASE_EXPIRED,
                category=ErrorCategory.SECURITY,
                message="Node lease expired",
            )

    def heartbeat(
        self, fence: int, ttl_seconds: float = 900.0, *, now_s: float | None = None
    ) -> None:
        self.assert_active_lease(fence, now_s)
        self.lease_expires_at = (time.time() if now_s is None else now_s) + ttl_seconds

    def handle_blast_verdict(self, passed: bool) -> None:
        self.lease_expires_at = 0.0
        if passed:
            self.status = NodeStatus.VERIFYING if self.review_required else NodeStatus.DONE
            return
        self.status = (
            NodeStatus.BLOCKED if self.attempts_used >= self.max_attempts else NodeStatus.FAILED
        )

    def approve_verifying(self, actor: ActorRole) -> None:
        if actor != ActorRole.HUMAN or self.status != NodeStatus.VERIFYING:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message="Only HUMAN can approve VERIFYING node",
            )
        self.status = NodeStatus.DONE

    def return_to_queue(self, actor: ActorRole) -> None:
        """Return to the queue only while attempt budget remains."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN can return node to queue",
            )
        if self.status not in (NodeStatus.VERIFYING, NodeStatus.FAILED, NodeStatus.BLOCKED):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot return node from {self.status.value}",
            )
        if self.attempts_used >= self.max_attempts:
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message="Attempt budget exhausted; cannot return to queue",
                hint="Use acceptCommit (accepted) or replaceNode (superseded)",
            )
        self.lease_tab_id = None
        self.lease_expires_at = 0.0
        self.status = NodeStatus.PENDING

    def accept_commit(self, actor: ActorRole, commit_oid: str, report_ref: str) -> None:
        """Terminal TD-HDG-RECOVERY-1 exit that does not forge a gate receipt."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN can acceptCommit",
            )
        if self.status not in (NodeStatus.BLOCKED, NodeStatus.FAILED):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"acceptCommit forbidden in status {self.status.value}",
            )
        self.accepted_commit_oid = commit_oid
        self.accepted_report_ref = report_ref
        self.status = NodeStatus.ACCEPTED

    def mark_superseded(self, actor: ActorRole, replacement_node_id: str) -> None:
        """Legal replacement outside the +20% growth cap."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN can supersede node",
            )
        if self.status not in (NodeStatus.BLOCKED, NodeStatus.FAILED, NodeStatus.PENDING):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot supersede node in status {self.status.value}",
            )
        self.superseded_by_node_id = replacement_node_id
        self.status = NodeStatus.SUPERSEDED

    def cancel(self, actor: ActorRole) -> None:
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN can cancel node",
                details={"check": "actor", "actor": actor.value},
            )
        if self.status.value in ("done", "accepted", "superseded", "cancelled"):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message="Cannot cancel terminal node",
                details={"check": "status", "node_id": self.node_id, "status": self.status.value},
            )
        self.lease_expires_at = 0.0
        self.status = NodeStatus.CANCELLED
