"""One replay-aware draft save inside the caller's writer transaction.

The replay lookup runs before the revision comparison, so a repeated request
returns the first receipt even after the graph moved on or the daemon
restarted. A new request is committed with its next draft revision and its
receipt in the same transaction; any later row failure rolls all three back.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

from application.use_cases.draft_graph_dto import (
    DraftEdge,
    DraftNode,
    DraftReceipt,
)
from application.use_cases.draft_graph_payload import scope_key
from domain.enums.domain_enums import TopologyPhase
from infrastructure.persistence.plan_draft_outcome import decode_outcome, encode_outcome
from infrastructure.persistence.plan_draft_support import (
    build_edges,
    build_node_ids,
    build_nodes,
    draft_revision_conflict,
    plan_not_draft,
    plan_not_found,
    request_conflict,
)
from infrastructure.persistence.plan_repository import load_plan
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_writer import save_plan
from infrastructure.persistence.replay_store import (
    insert_replay,
    load_replay,
)

_OPERATION = "plan.save_draft"


def save_draft_if_current(
    connection: sqlite3.Connection,
    project_id: str,
    plan_id: str,
    expected_revision: int,
    nodes: tuple[DraftNode, ...],
    edges: tuple[DraftEdge, ...],
    *,
    request_id: str,
    request_digest: str,
    actor_id: str,
) -> DraftReceipt:
    """Replay or commit one graph only while the draft revision matches."""
    scope = scope_key(plan_id, actor_id)
    record = load_replay(connection, _OPERATION, scope, request_id)
    if record is not None:
        if record.request_digest != request_digest:
            request_conflict(request_id)
        return decode_outcome(record)

    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        plan_not_found(plan_id, project_id)
    if plan.topology.phase != TopologyPhase.DRAFT:
        plan_not_draft(plan_id, plan.topology.phase)
    current = plan.topology.draft_revision
    if current != expected_revision:
        draft_revision_conflict(plan_id, expected_revision, current)

    stamp = now_ms()
    ids = build_node_ids(plan, nodes)
    plan_nodes = build_nodes(plan, nodes, ids, stamp)
    plan_edges = build_edges(edges, ids)
    revision = expected_revision + 1
    topology = replace(plan.topology, draft_revision=revision)
    saved = replace(
        plan,
        topology=topology,
        nodes=plan_nodes,
        edges=plan_edges,
        updated_at_epoch_ms=stamp,
    )
    receipt = DraftReceipt(
        plan_id=plan_id,
        request_id=request_id,
        revision=revision,
        node_ids=tuple(sorted(ids.items())),
        edges=tuple(sorted((edge.src_node_id, edge.dst_node_id) for edge in plan_edges)),
    )
    insert_replay(
        connection,
        _OPERATION,
        scope,
        request_id,
        request_digest,
        encode_outcome(receipt),
        stamp,
    )
    save_plan(connection, saved, project_id)
    return receipt


__all__ = ["save_draft_if_current"]
