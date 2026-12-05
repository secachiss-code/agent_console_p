"""Commit one H07 node replacement and its edge rewire in a writer transaction.

The old node is resolved inside the caller's project before the plan graph is
loaded. The replacement receives a fresh ``nod_`` id, every incoming and
outgoing edge is remapped onto it, and duplicate endpoints are collapsed. The
dependency graph and the parent forest are both rechecked for cycles before the
old row is marked ``SUPERSEDED``. The old attempts, the frozen baseline, and the
growth counter remain stored; only the old fence advances and its lease columns
are cleared. The caller's transaction is reused, so a failure while writing the
replacement node or a later edge rolls the status, fence, node, and every edge
back together.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import final

from application.use_cases.draft_graph_dto import DraftNode
from application.use_cases.replace_node_dto import ReplacementReceipt
from core.tools.id_generator import IdGenerator
from domain.enums.domain_enums import ActorRole, TopologyPhase
from infrastructure.persistence.node_recovery_support import load_node
from infrastructure.persistence.node_replace_graph import validate_graph
from infrastructure.persistence.node_replace_receipt import receipt
from infrastructure.persistence.node_replace_support import (
    parent_id,
    phase_refusal,
    replacement_node,
    require_eligible,
    require_fresh_key,
    revoke_lease,
    rewired_edges,
    role_forbidden,
)
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_writer import save_plan


@final
class NodeReplacement:
    """One atomic node replacement inside the project writer callback."""

    def __init__(self, connection: sqlite3.Connection, project_id: str) -> None:
        self._connection: sqlite3.Connection = connection
        self._project_id: str = project_id

    def replace(
        self,
        old_id: str,
        replacement: DraftNode,
        actor: ActorRole,
    ) -> ReplacementReceipt:
        """Replace one node, move its edges, and retire its execution right."""
        if actor is not ActorRole.HUMAN:
            role_forbidden()
        plan, old = load_node(self._connection, self._project_id, old_id)
        if plan.topology.phase is not TopologyPhase.FROZEN:
            phase_refusal(plan.plan_id, plan.topology.phase)
        require_eligible(old)
        require_fresh_key(plan, old, replacement)

        stamp = now_ms()
        new_id = IdGenerator.node_id()
        new_node = replacement_node(
            plan,
            old,
            replacement,
            new_id,
            parent_id(plan, old, replacement, new_id),
            stamp,
        )
        edges = rewired_edges(plan.edges, old.node_id, new_node.node_id)
        validate_graph(plan, new_node, edges)

        old.mark_superseded(actor, new_node.node_id)
        revoke_lease(old, stamp)
        updated = replace(
            plan,
            nodes=(*plan.nodes, new_node),
            edges=edges,
            updated_at_epoch_ms=stamp,
        )
        save_plan(self._connection, updated, self._project_id)
        return receipt(plan, old, new_node, edges, stamp)


def replace_plan_node(
    connection: sqlite3.Connection,
    project_id: str,
    old_id: str,
    replacement: DraftNode,
    actor: ActorRole,
) -> ReplacementReceipt:
    """Run one complete H07 replacement on the caller's connection."""
    return NodeReplacement(connection, project_id).replace(old_id, replacement, actor)


__all__ = ["NodeReplacement", "replace_plan_node"]
