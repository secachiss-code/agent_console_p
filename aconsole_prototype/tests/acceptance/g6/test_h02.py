"""H02: project the ready L1 nodes of one frozen plan.

The plan is a real frozen aggregate with ``a -> b`` plus ``c``, whose paths
overlap ``a``. While ``a`` is active, ``b`` waits for its predecessor and ``c``
waits for the live scope, so the projection is empty. After ``a`` completes,
both ``b`` and ``c`` appear in stable node-key order. A pending node with a live
lease is excluded, and the structured readiness issue names the blocking scope.
"""

from __future__ import annotations

from dataclasses import replace

from application.use_cases.list_ready_nodes import (
    ReadinessIssue,
    Scope,
    list_ready,
    live_scopes,
    readiness_issue,
)
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import NodeStatus, TopologyPhase

_PROJECT = "prj_h02"
_PLAN = "pln_h02"
_A = "nod_h02_a"
_B = "nod_h02_b"
_C = "nod_h02_c"
_NOW = 1_700_000_000.0
_NOW_MS = 1_700_000_000_000
_CONTRACT = "a" * 64


def test_ready_projection_waits_for_predecessor_and_live_scope() -> None:
    active = _plan(
        replace(
            _node(_A, "A", ("src/billing/api.py",)),
            status=NodeStatus.IN_PROGRESS,
            lease_id="lease_h02_a",
            lease_tab_id="tab_h02_a",
            lease_expires_at=_NOW + 600.0,
            fence=1,
            attempts_used=1,
        ),
        _node(_B, "B", ("src/docs/readme.md",)),
        _node(_C, "C", ("src/billing",)),
    )

    before = list_ready(active, live_scopes(active, now=_NOW), now=_NOW)
    assert before == ()
    b_issue = readiness_issue(active, _get(active, _B), live_scopes(active, now=_NOW), now=_NOW)
    assert b_issue is not None
    assert b_issue.check == "predecessors"
    assert b_issue.unfinished_predecessors == ("A",)
    c_issue = readiness_issue(active, _get(active, _C), live_scopes(active, now=_NOW), now=_NOW)
    assert c_issue is not None
    assert c_issue.check == "paths_overlap"
    assert c_issue.conflicting_scope is not None
    assert c_issue.conflicting_scope.node_key == "A"

    completed = _plan(
        replace(
            _node(_A, "A", ("src/billing/api.py",)),
            status=NodeStatus.DONE,
            attempts_used=1,
        ),
        _node(_B, "B", ("src/docs/readme.md",)),
        _node(_C, "C", ("src/billing",)),
    )
    after = list_ready(completed, live_scopes(completed, now=_NOW), now=_NOW)
    assert tuple(node.node_key for node in after) == ("B", "C")
    assert tuple(node.node_id for node in after) == (_B, _C)


def test_pending_live_lease_and_partial_predecessor_are_excluded() -> None:
    waiting_a = _plan(
        replace(
            _node(_A, "A", ("src/billing/api.py",)),
            status=NodeStatus.IN_PROGRESS,
            lease_id="lease_h02_a",
            lease_tab_id="tab_h02_a",
            lease_expires_at=_NOW + 600.0,
            fence=1,
        ),
        _node(_B, "B", ("src/docs/readme.md",)),
        _node(_C, "C", ("src/billing",)),
    )
    assert tuple(node.node_key for node in list_ready(waiting_a, now=_NOW)) == ("C",)

    leased = _plan(
        replace(
            _node(_A, "A", ("src/billing/api.py",)),
            status=NodeStatus.DONE,
        ),
        replace(
            _node(_B, "B", ("src/docs/readme.md",)),
            lease_id="lease_h02_b",
            lease_tab_id="tab_h02_b",
            lease_expires_at=_NOW + 60.0,
        ),
        _node(_C, "C", ("src/billing",)),
    )
    issue = readiness_issue(leased, _get(leased, _B), now=_NOW)
    assert issue == ReadinessIssue(
        "lease",
        "Node 'B' already has a live lease",
    )
    assert tuple(node.node_key for node in list_ready(leased, now=_NOW)) == ("C",)

    expired = replace(
        _get(leased, _B),
        lease_expires_at=_NOW - 1.0,
    )
    expired_plan = replace(
        leased,
        nodes=(_get(leased, _A), expired, _get(leased, _C)),
    )
    assert tuple(node.node_key for node in list_ready(expired_plan, now=_NOW)) == ("B", "C")


def test_scope_projection_is_deterministic() -> None:
    plan = _plan(
        replace(_node(_A, "A", ("src/billing/api.py",)), status=NodeStatus.DONE),
        _node(_B, "B", ("src/docs/readme.md",)),
        _node(_C, "C", ("src/design",)),
    )
    first = Scope(paths=("src/design",), tab_id="tab_h02_x", node_key="X")
    second = Scope(paths=("src/other",), tab_id="tab_h02_y", node_key="Y")
    assert tuple(node.node_key for node in list_ready(plan, (first, second), now=_NOW)) == ("B",)
    assert tuple(node.node_key for node in list_ready(plan, (second, first), now=_NOW)) == ("B",)


def _plan(*nodes: PlanNode) -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H02 ready",
            phase=TopologyPhase.FROZEN,
            contract_sha256=_CONTRACT,
        ),
        nodes=nodes,
        edges=(PlanEdge(_A, _B, "blocks"),),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _get(plan: PlanAggregate, node_id: str) -> PlanNode:
    node = plan.by_id(node_id)
    assert node is not None
    return node


def _node(node_id: str, key: str, paths: tuple[str, ...]) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=key,
        level=1,
        paths=paths,
        title=key,
        status=NodeStatus.PENDING,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
