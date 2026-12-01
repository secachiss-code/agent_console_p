"""SQL used by the D18 plan graph repository.

The topology is selected together with its nodes and edges. Edge selection
starts from rows that touch this plan, so a row with one foreign endpoint is
visible to the repository and can be rejected instead of silently ignored.
Writes upsert the topology first, then the FK-dependent nodes and edges. The
node upsert keeps the stored optimistic-lock version on conflict; only D19
moves it.
"""

from __future__ import annotations

TOPOLOGY_COLUMNS = (
    "plan_id",
    "project_id",
    "title",
    "phase",
    "baseline_nodes",
    "gross_added",
    "growth_limit_ratio",
    "contract_sha256",
    "gates_sha256",
    "frozen_at_epoch_ms",
    "created_at_epoch_ms",
    "updated_at_epoch_ms",
    "draft_revision",
)

NODE_COLUMNS = (
    "node_id",
    "plan_id",
    "parent_node_id",
    "node_key",
    "level",
    "title",
    "description",
    "paths_json",
    "artifact_paths_json",
    "invariants",
    "gate_profile_json",
    "status",
    "review_required",
    "max_attempts",
    "attempts_used",
    "priority",
    "lease_id",
    "fence",
    "lease_tab_id",
    "lease_expires_at_epoch_ms",
    "accepted_commit_oid",
    "accepted_report_ref",
    "superseded_by_node_id",
    "model_override",
    "created_at_epoch_ms",
    "updated_at_epoch_ms",
    "version",
    "lease_boot_id",
)

EDGE_COLUMNS = ("src_node_id", "dst_node_id", "kind")

_NODE_PLACEHOLDERS = ", ".join("?" for _ in NODE_COLUMNS)

SELECT_TOPOLOGY = " ".join(
    (
        "SELECT",
        ", ".join(TOPOLOGY_COLUMNS),
        "FROM plan_topologies WHERE plan_id = ? AND project_id = ?",
    )
)

SELECT_NODES = " ".join(
    (
        "SELECT",
        ", ".join(NODE_COLUMNS),
        "FROM plan_nodes WHERE plan_id = ? ORDER BY node_id",
    )
)

SELECT_EDGES = " ".join(
    (
        "SELECT",
        ", ".join(f"e.{column}" for column in EDGE_COLUMNS),
        "FROM plan_edges AS e",
        "WHERE e.src_node_id IN (SELECT node_id FROM plan_nodes WHERE plan_id = ?)",
        "OR e.dst_node_id IN (SELECT node_id FROM plan_nodes WHERE plan_id = ?)",
        "ORDER BY e.src_node_id, e.dst_node_id",
    )
)

SAVE_TOPOLOGY = " ".join(
    (
        "INSERT INTO plan_topologies (",
        ", ".join(TOPOLOGY_COLUMNS),
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        "ON CONFLICT(plan_id) DO UPDATE SET",
        "project_id = excluded.project_id,",
        "title = excluded.title,",
        "phase = excluded.phase,",
        "baseline_nodes = excluded.baseline_nodes,",
        "gross_added = excluded.gross_added,",
        "growth_limit_ratio = excluded.growth_limit_ratio,",
        "contract_sha256 = excluded.contract_sha256,",
        "gates_sha256 = excluded.gates_sha256,",
        "frozen_at_epoch_ms = excluded.frozen_at_epoch_ms,",
        "updated_at_epoch_ms = excluded.updated_at_epoch_ms,",
        "draft_revision = excluded.draft_revision",
        "WHERE plan_topologies.project_id = excluded.project_id",
    )
)

SAVE_NODE = " ".join(
    (
        "INSERT INTO plan_nodes (",
        ", ".join(NODE_COLUMNS),
        f") VALUES ({_NODE_PLACEHOLDERS})",
        "ON CONFLICT(node_id) DO UPDATE SET",
        "plan_id = excluded.plan_id,",
        "parent_node_id = excluded.parent_node_id,",
        "node_key = excluded.node_key,",
        "level = excluded.level,",
        "title = excluded.title,",
        "description = excluded.description,",
        "paths_json = excluded.paths_json,",
        "artifact_paths_json = excluded.artifact_paths_json,",
        "invariants = excluded.invariants,",
        "gate_profile_json = excluded.gate_profile_json,",
        "status = excluded.status,",
        "review_required = excluded.review_required,",
        "max_attempts = excluded.max_attempts,",
        "attempts_used = excluded.attempts_used,",
        "priority = excluded.priority,",
        "lease_id = excluded.lease_id,",
        "fence = excluded.fence,",
        "lease_tab_id = excluded.lease_tab_id,",
        "lease_expires_at_epoch_ms = excluded.lease_expires_at_epoch_ms,",
        "accepted_commit_oid = excluded.accepted_commit_oid,",
        "accepted_report_ref = excluded.accepted_report_ref,",
        "superseded_by_node_id = excluded.superseded_by_node_id,",
        "model_override = excluded.model_override,",
        "updated_at_epoch_ms = excluded.updated_at_epoch_ms,",
        "lease_boot_id = excluded.lease_boot_id",
        "WHERE plan_nodes.plan_id = excluded.plan_id",
    )
)

SAVE_EDGE = " ".join(
    (
        "INSERT INTO plan_edges (src_node_id, dst_node_id, kind)",
        "VALUES (?, ?, ?)",
    )
)

DELETE_PLAN_EDGES = " ".join(
    (
        "DELETE FROM plan_edges",
        "WHERE src_node_id IN (SELECT node_id FROM plan_nodes WHERE plan_id = ?)",
        "OR dst_node_id IN (SELECT node_id FROM plan_nodes WHERE plan_id = ?)",
    )
)

SELECT_NODE_IDS = "SELECT node_id FROM plan_nodes WHERE plan_id = ?"

DELETE_NODE = "DELETE FROM plan_nodes WHERE plan_id = ? AND node_id = ?"

ABANDON_RUNNING_ATTEMPTS = " ".join(
    (
        "UPDATE node_attempts",
        "SET status = ?, ended_at_epoch_ms = ?, failure_reason = ?",
        "WHERE status = ?",
        "AND node_id IN (SELECT node_id FROM plan_nodes WHERE plan_id = ?)",
    )
)

DEFAULT_PLAN_GROWTH = 0.20

__all__ = [
    "ABANDON_RUNNING_ATTEMPTS",
    "DEFAULT_PLAN_GROWTH",
    "DELETE_NODE",
    "DELETE_PLAN_EDGES",
    "EDGE_COLUMNS",
    "NODE_COLUMNS",
    "SAVE_EDGE",
    "SAVE_NODE",
    "SAVE_TOPOLOGY",
    "SELECT_EDGES",
    "SELECT_NODE_IDS",
    "SELECT_NODES",
    "SELECT_TOPOLOGY",
    "TOPOLOGY_COLUMNS",
]
