"""SQLite unit of work for the H01 freeze, H10 extension, and H16 abort.

The writer serializes the draft read, the domain freeze, the topology/node
upsert, and the edge replacement in one ``BEGIN IMMEDIATE`` transaction. A
manual extension reads only the topology row and updates the growth counter in
place, leaving the frozen graph untouched. An operator abort moves the phase,
revokes active leases and fences, and abandons running attempts in one commit.
The application never commits: :class:`SqliteWriterThread` commits after the
callback returns and rolls the whole change back when any statement fails.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import final

from application.use_cases.abort_plan_dto import AbortedPlan
from application.use_cases.apply_gate_verdict_dto import VerdictApplication
from application.use_cases.approve_verifying_dto import (
    NodeSnapshot as ApproveVerifyingSnapshot,
)
from application.use_cases.begin_node_step_dto import OpenStep
from application.use_cases.cancel_node_dto import NodeSnapshot as CancelNodeSnapshot
from application.use_cases.claim_node import LeaseReceipt
from application.use_cases.draft_graph_dto import DraftEdge, DraftNode, DraftReceipt
from application.use_cases.enqueue_gate_blast import GateReceipt
from application.use_cases.escalate_node_dto import InboxItem
from application.use_cases.freeze_plan import FrozenPlan, prepare_frozen_plan
from application.use_cases.plan_addition_dto import AdditionReceipt
from application.use_cases.recover_attempts_dto import RecoverySummary
from application.use_cases.recover_node_dto import RecoveryReceipt
from application.use_cases.replace_node_dto import ReplacementReceipt
from application.use_cases.return_node_to_queue_dto import NodeSnapshot
from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.enums.domain_enums import (
    ActorRole,
    EscalationReason,
    L2StepCursor,
    TopologyPhase,
)
from infrastructure.persistence.attempt_recovery_ops import recover_stale_attempts
from infrastructure.persistence.attempt_repository import (
    StepReceipt,
    find_step_by_request,
)
from infrastructure.persistence.node_approve_ops import (
    approve_verifying as persist_approve_verifying,
)
from infrastructure.persistence.node_begin_step_ops import open_node_step
from infrastructure.persistence.node_cancel_ops import (
    cancel_node as persist_cancel_node,
)
from infrastructure.persistence.node_recovery_ops import accept_node_commit
from infrastructure.persistence.node_replace_ops import replace_plan_node
from infrastructure.persistence.node_reset_step_ops import (
    reset_open_step as persist_reset_open_step,
)
from infrastructure.persistence.node_return_ops import (
    return_node_to_queue as persist_return_to_queue,
)
from infrastructure.persistence.node_step_submit_ops import submit_node_step
from infrastructure.persistence.node_verdict_ops import (
    apply_gate_verdict as persist_gate_verdict,
)
from infrastructure.persistence.plan_abort_ops import abort_plan
from infrastructure.persistence.plan_claim_ops import compare_and_set_claim
from infrastructure.persistence.plan_complete_ops import complete_plan
from infrastructure.persistence.plan_draft_ops import save_draft_if_current
from infrastructure.persistence.plan_heartbeat_ops import compare_and_set_heartbeat
from infrastructure.persistence.plan_inbox_ops import add_plan_inbox_once
from infrastructure.persistence.plan_repository import load_plan, load_topology
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_writer import save_plan, save_topology
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


@final
class SqlitePlanUnitOfWork:
    """A project-scoped plan adapter over the published state writer."""

    def __init__(self, project_id: str, writer: SqliteWriterThread) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer

    @property
    def project_id(self) -> str:
        return self._project_id

    async def freeze(
        self,
        plan_id: str,
        actor: ActorRole,
        items: tuple[FreezeContractItem, ...],
        edges: tuple[PlanEdge, ...],
    ) -> FrozenPlan:
        return await self._writer.submit(
            lambda connection: self._freeze(connection, plan_id, actor, items, edges),
        )

    async def abort(self, plan_id: str, actor: ActorRole) -> AbortedPlan:
        """Abort the plan and revoke its live execution rights in one commit."""
        return await self._writer.submit(
            lambda connection: abort_plan(
                connection,
                self._project_id,
                plan_id,
                actor,
            ),
        )

    async def complete(self, plan_id: str, expected_revision: int) -> TopologyPhase:
        """Complete the plan after rechecking all required obligations."""
        return await self._writer.submit(
            lambda connection: complete_plan(
                connection,
                self._project_id,
                plan_id,
                expected_revision,
            ),
        )

    async def complete_plan(
        self,
        plan_id: str,
        expected_revision: int,
    ) -> TopologyPhase:
        """Alias matching the H15 application command name."""
        return await self.complete(plan_id, expected_revision)

    async def load_plan(self, plan_id: str) -> PlanAggregate | None:
        """Read the current plan graph for the H26 ready-node projection."""
        return await self._writer.submit(
            lambda connection: load_plan(connection, self._project_id, plan_id),
        )

    async def compare_and_set_claim(
        self,
        node_id: str,
        expected_version: int,
        lease_id: str,
        tab_id: str,
        boot_id: str | None = None,
    ) -> LeaseReceipt:
        """Recheck and commit one node claim in the project writer."""
        return await self._writer.submit(
            lambda connection: compare_and_set_claim(
                connection,
                self._project_id,
                node_id,
                expected_version,
                lease_id,
                tab_id,
                boot_id,
            ),
        )

    async def compare_and_set_heartbeat(
        self,
        node_id: str,
        fence: int,
        tab_id: str,
        boot_id: str | None,
        now: float,
    ) -> LeaseReceipt:
        """Recheck and extend one live lease in the project writer."""
        return await self._writer.submit(
            lambda connection: compare_and_set_heartbeat(
                connection,
                self._project_id,
                node_id,
                fence,
                tab_id,
                boot_id,
                now,
            ),
        )

    async def recover_attempts(
        self,
        project_id: str,
        boot_id: str,
    ) -> RecoverySummary:
        """Abandon running attempts of a previous boot in the project writer."""
        return await self._writer.submit(
            lambda connection: recover_stale_attempts(
                connection,
                project_id,
                boot_id,
            ),
        )

    async def accept_commit(
        self,
        node_id: str,
        commit_oid: str,
        report_ref: str,
        actor: ActorRole,
    ) -> RecoveryReceipt:
        """Accept one exhausted node and write its audit in the project writer."""
        return await self._writer.submit(
            lambda connection: accept_node_commit(
                connection,
                self._project_id,
                node_id,
                commit_oid,
                report_ref,
                actor,
            ),
        )

    async def return_to_queue(
        self,
        node_id: str,
        expected_version: int,
        actor: ActorRole,
    ) -> NodeSnapshot:
        """Return one eligible node to PENDING in the project writer."""
        return await self._writer.submit(
            lambda connection: persist_return_to_queue(
                connection,
                self._project_id,
                node_id,
                expected_version,
                actor,
            ),
        )

    async def return_node_to_queue(
        self,
        node_id: str,
        expected_version: int,
        actor: ActorRole,
    ) -> NodeSnapshot:
        """Alias matching the H17 application command name."""
        return await self.return_to_queue(node_id, expected_version, actor)

    async def cancel(
        self,
        node_id: str,
        expected_version: int,
        actor: ActorRole,
    ) -> CancelNodeSnapshot:
        """Cancel one node and revoke its live lease in the project writer."""
        return await self._writer.submit(
            lambda connection: persist_cancel_node(
                connection,
                self._project_id,
                node_id,
                expected_version,
                actor,
            ),
        )

    async def cancel_node(
        self,
        node_id: str,
        expected_version: int,
        actor: ActorRole,
    ) -> CancelNodeSnapshot:
        """Alias matching the H18 application command name."""
        return await self.cancel(node_id, expected_version, actor)

    async def approve(
        self,
        node_id: str,
        receipt_id: str,
        expected_hash: str,
        actor: ActorRole,
    ) -> ApproveVerifyingSnapshot:
        """Approve one VERIFYING node with its matching receipt in the writer."""
        return await self._writer.submit(
            lambda connection: persist_approve_verifying(
                connection,
                self._project_id,
                node_id,
                receipt_id,
                expected_hash,
                actor,
            ),
        )

    async def approve_verifying(
        self,
        node_id: str,
        receipt_id: str,
        expected_hash: str,
        actor: ActorRole,
    ) -> ApproveVerifyingSnapshot:
        """Alias matching the H19 application command name."""
        return await self.approve(node_id, receipt_id, expected_hash, actor)

    async def find_step_by_request(
        self,
        attempt_id: str,
        request_id: str,
    ) -> StepReceipt | None:
        """Read one committed L2 receipt through the published writer."""
        return await self._writer.submit(
            lambda connection: find_step_by_request(connection, attempt_id, request_id),
        )

    async def apply_gate_verdict(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        """Attach one gate verdict to its current attempt in the project writer."""
        return await self._writer.submit(
            lambda connection: persist_gate_verdict(
                connection,
                self._project_id,
                job_id,
                node_id,
                attempt_id,
                fence,
                receipt,
            ),
        )

    async def apply_verdict(
        self,
        job_id: str,
        node_id: str,
        attempt_id: str,
        fence: int,
        receipt: GateReceipt,
    ) -> VerdictApplication:
        """Alias matching the H25 application command name."""
        return await self.apply_gate_verdict(
            job_id,
            node_id,
            attempt_id,
            fence,
            receipt,
        )

    async def open_step(
        self,
        node_id: str,
        attempt_id: str,
        fence: int,
        tab_id: str,
        boot_id: str | None,
        now: float,
    ) -> OpenStep:
        """Read the live attempt cursor and scoped node in the project writer."""
        return await self._writer.submit(
            lambda connection: open_node_step(
                connection,
                self._project_id,
                node_id,
                attempt_id,
                fence,
                tab_id,
                boot_id,
                now,
            ),
        )

    async def reset_open_step(
        self,
        attempt_id: str,
        cursor: L2StepCursor,
        fence: int,
    ) -> OpenStep:
        """Revalidate and discard only the transient open step in the writer."""
        return await self._writer.submit(
            lambda connection: persist_reset_open_step(
                connection,
                self._project_id,
                attempt_id,
                cursor,
                fence,
            ),
        )

    async def add_plan_inbox_once(
        self,
        node_id: str,
        attempt_id: str,
        reason: EscalationReason | str,
    ) -> InboxItem:
        """Insert one stable escalation note in the project writer."""
        return await self._writer.submit(
            lambda connection: add_plan_inbox_once(
                connection,
                self._project_id,
                node_id,
                attempt_id,
                reason,
            ),
        )

    async def submit_step(
        self,
        attempt_id: str,
        fence: int,
        request_id: str,
        request_digest: str,
        submission: StepSubmission,
        tab_id: str,
        boot_id: str | None,
        now: float,
    ) -> StepReceipt:
        """Replay or commit one L2 block in the project writer."""
        return await self._writer.submit(
            lambda connection: submit_node_step(
                connection,
                self._project_id,
                attempt_id,
                fence,
                request_id,
                request_digest,
                submission,
                tab_id,
                boot_id,
                now,
            ),
        )

    async def replace_node(
        self,
        old_id: str,
        replacement: DraftNode,
        actor: ActorRole,
    ) -> ReplacementReceipt:
        """Create the replacement and move its edges in the project writer."""
        return await self._writer.submit(
            lambda connection: replace_plan_node(
                connection,
                self._project_id,
                old_id,
                replacement,
                actor,
            ),
        )

    async def replace(
        self,
        old_id: str,
        replacement: DraftNode,
        actor: ActorRole,
    ) -> ReplacementReceipt:
        """Alias matching the H07 application command name."""
        return await self.replace_node(old_id, replacement, actor)

    async def register_manual_addition(
        self,
        plan_id: str,
        actor: ActorRole,
        count: int,
    ) -> AdditionReceipt:
        """Apply and persist one frozen-plan growth in the project writer."""
        return await self._writer.submit(
            lambda connection: self._register_manual_addition(
                connection,
                plan_id,
                actor,
                count,
            ),
        )

    async def save_draft_if_current(
        self,
        plan_id: str,
        expected_revision: int,
        nodes: tuple[DraftNode, ...],
        edges: tuple[DraftEdge, ...],
        *,
        request_id: str,
        request_digest: str,
        actor_id: str,
    ) -> DraftReceipt:
        """Replay or commit one draft graph inside the project writer."""
        return await self._writer.submit(
            lambda connection: save_draft_if_current(
                connection,
                self._project_id,
                plan_id,
                expected_revision,
                nodes,
                edges,
                request_id=request_id,
                request_digest=request_digest,
                actor_id=actor_id,
            ),
        )

    def _freeze(
        self,
        connection: sqlite3.Connection,
        plan_id: str,
        actor: ActorRole,
        items: tuple[FreezeContractItem, ...],
        edges: tuple[PlanEdge, ...],
    ) -> FrozenPlan:
        plan = load_plan(connection, self._project_id, plan_id)
        if plan is None:
            raise _plan_not_found(plan_id)
        if plan.topology.phase == TopologyPhase.FROZEN:
            return _snapshot(plan)
        stamp = now_ms()
        frozen = replace(
            prepare_frozen_plan(plan, actor, items, edges),
            frozen_at_epoch_ms=stamp,
            updated_at_epoch_ms=stamp,
        )
        save_plan(connection, frozen, self._project_id)
        return _snapshot(frozen)

    def _register_manual_addition(
        self,
        connection: sqlite3.Connection,
        plan_id: str,
        actor: ActorRole,
        count: int,
    ) -> AdditionReceipt:
        plan = load_topology(connection, self._project_id, plan_id)
        if plan is None:
            raise _plan_not_found(plan_id)
        plan.topology.register_manual_addition(actor, count=count)
        updated = replace(plan, updated_at_epoch_ms=now_ms())
        save_topology(connection, updated, self._project_id)
        topology = updated.topology
        return AdditionReceipt(
            plan_id=topology.plan_id,
            phase=topology.phase,
            baseline_nodes=topology.baseline_nodes,
            gross_added=topology.gross_added,
            applied_count=count,
            growth_limit_ratio=topology.growth_limit_ratio,
        )


def _plan_not_found(plan_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"draft plan '{plan_id}' was not found in this project",
        details={"check": "plan_scope", "plan_id": plan_id},
    )


def _snapshot(plan: PlanAggregate) -> FrozenPlan:
    return FrozenPlan(
        topology=replace(plan.topology),
        nodes=plan.nodes,
        edges=plan.edges,
        project_id=plan.project_id,
        frozen_at_epoch_ms=plan.frozen_at_epoch_ms,
    )


__all__ = ["SqlitePlanUnitOfWork"]
