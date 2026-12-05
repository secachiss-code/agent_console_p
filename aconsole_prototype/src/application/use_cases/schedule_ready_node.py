"""Dispatch the most valuable ready L1 node through the H03 claim.

``ScheduleReadyNode`` is the application boundary for H26. It reads one fresh
project plan snapshot, projects the ready L1 nodes with :func:`list_ready`,
and orders them by the longest remaining blocking path descending and by the
stable node key ascending. The winner is handed to the H03 compare-and-set
claim, which rechecks readiness inside the writer transaction.

A claim can lose to another scheduler or to a node that stopped being ready
between the projection and the commit. That is a candidate conflict, not a
scheduler failure: the projection is reloaded and another candidate is chosen
inside a bounded number of attempts. An empty queue returns ``None`` without
calling the claim at all.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, final

from application.use_cases.claim_node import (
    ClaimNode,
    ClaimNodeUnitOfWork,
    LeaseReceipt,
    Principal,
)
from application.use_cases.list_ready_nodes import (
    ReadyNode,
    Scope,
    list_ready,
    live_scopes,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.graph.graph_algorithms import GraphAlgorithms

DEFAULT_CLAIM_ATTEMPTS = 3

_CANDIDATE_CONFLICT_CODES: frozenset[ErrorCode] = frozenset(
    (
        ErrorCode.ATTEMPTS_EXHAUSTED,
        ErrorCode.NODE_TRANSITION_INVALID,
        ErrorCode.NODE_VERSION_CONFLICT,
        ErrorCode.SCOPE_VIOLATION,
    )
)


class ScheduleReadyNodeUnitOfWork(ClaimNodeUnitOfWork, Protocol):
    """A project-scoped unit of work that also exposes a plan snapshot."""

    async def load_plan(self, plan_id: str) -> PlanAggregate | None:
        """Read the current plan graph before projecting its ready L1 nodes."""
        ...


type LeaseIdFactory = Callable[[str, str], str]


def longest_remaining_paths(plan: PlanAggregate) -> dict[str, int]:
    """Return the blocking path length from each node key to a sink.

    Only ``blocks`` edges participate because they are the dependency edges
    that H02 uses for readiness. The computation reuses the Kahn layer order,
    so it is O(V+E+sorting) including the deterministic adjacency walk.
    """
    key_by_id = {node.node_id: node.node_key for node in plan.nodes}
    node_keys = tuple(key_by_id.values())
    if not node_keys:
        return {}
    edges = tuple(
        (key_by_id[edge.src_node_id], key_by_id[edge.dst_node_id])
        for edge in plan.edges
        if edge.kind == "blocks" and edge.src_node_id in key_by_id and edge.dst_node_id in key_by_id
    )
    layers = GraphAlgorithms.compute_layers_kahn(node_keys, edges)
    children: dict[str, list[str]] = {key: [] for key in node_keys}
    for source, target in edges:
        children[source].append(target)
    distance: dict[str, int] = {key: 0 for key in node_keys}
    for layer in reversed(layers):
        for key in layer:
            targets = children[key]
            distance[key] = 1 + max(distance[target] for target in targets) if targets else 0
    return distance


def select_ready_node(
    plan: PlanAggregate,
    active_scopes: tuple[Scope, ...] = (),
    *,
    now: float | None = None,
) -> ReadyNode | None:
    """Pick the ready L1 node with the longest remaining path, then lowest key."""
    candidates = list_ready(plan, active_scopes, now=now)
    if not candidates:
        return None
    priority = longest_remaining_paths(plan)
    return min(
        candidates,
        key=lambda node: (
            -priority.get(node.node_key, 0),
            node.node_key,
            node.node_id,
        ),
    )


@dataclass(frozen=True, slots=True)
class _ClaimPrincipal:
    """The explicit scheduling tab presented to the H03 claim boundary."""

    project_id: str
    tab_id: str
    boot_id: str | None


@final
class ScheduleReadyNode:
    """Select one ready L1 node and claim it under the current fence."""

    def __init__(
        self,
        uow: ScheduleReadyNodeUnitOfWork,
        *,
        lease_id_factory: LeaseIdFactory | None = None,
        max_claim_attempts: int = DEFAULT_CLAIM_ATTEMPTS,
    ) -> None:
        if max_claim_attempts < 1:
            raise ValueError("max_claim_attempts must be positive")
        self._uow: ScheduleReadyNodeUnitOfWork = uow
        self._lease_id_factory: LeaseIdFactory = (
            _new_lease_id if lease_id_factory is None else lease_id_factory
        )
        self._max_claim_attempts: int = max_claim_attempts

    async def schedule(
        self,
        principal: Principal,
        plan_id: str,
        tab_id: str,
    ) -> LeaseReceipt | None:
        """Claim the best ready L1 node, or return ``None`` for an empty queue."""
        safe_plan_id = _required_id(plan_id, "plan_id")
        lease_tab_id = _required_tab(principal, tab_id)
        boot_id = _optional_boot(principal)
        _authorize_project(principal, self._uow.project_id)
        claim = ClaimNode(self._uow)
        lease_principal = _ClaimPrincipal(
            self._uow.project_id,
            lease_tab_id,
            boot_id,
        )
        last_conflict: AconsoleError | None = None
        for _ in range(self._max_claim_attempts):
            plan = await self._uow.load_plan(safe_plan_id)
            if plan is None:
                raise _plan_not_found(safe_plan_id)
            now = time.time()
            selected = select_ready_node(
                plan,
                live_scopes(plan, exclude_tab_id=lease_tab_id, now=now),
                now=now,
            )
            if selected is None:
                return None
            lease_id = _required_id(
                self._lease_id_factory(safe_plan_id, selected.node_id),
                "lease_id",
            )
            try:
                return await claim.claim(
                    lease_principal,
                    selected.node_id,
                    selected.version,
                    lease_id,
                )
            except AconsoleError as error:
                if error.code not in _CANDIDATE_CONFLICT_CODES:
                    raise
                last_conflict = error
        if last_conflict is not None:
            raise last_conflict
        return None

    async def execute(
        self,
        principal: Principal,
        plan_id: str,
        tab_id: str,
    ) -> LeaseReceipt | None:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.schedule(principal, plan_id, tab_id)

    async def dispatch(
        self,
        principal: Principal,
        plan_id: str,
        tab_id: str,
    ) -> LeaseReceipt | None:
        """Compatibility entry point for dispatcher bindings."""
        return await self.schedule(principal, plan_id, tab_id)


def _new_lease_id(plan_id: str, node_id: str) -> str:
    return f"lease_{plan_id}_{node_id}_{uuid.uuid4().hex}"


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _required_tab(principal: Principal, tab_id: object) -> str:
    safe_tab_id = _required_id(tab_id, "tab_id")
    authenticated: object = getattr(principal, "tab_id", None)
    if isinstance(authenticated, str) and authenticated and authenticated != safe_tab_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_TAB_MISMATCH,
            category=ErrorCategory.SECURITY,
            message="schedule tab does not match the authenticated tab",
            details={
                "check": "tab",
                "authenticated_tab_id": authenticated,
                "requested_tab_id": safe_tab_id,
            },
        )
    return safe_tab_id


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot schedule a node in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _optional_boot(principal: Principal) -> str | None:
    raw: object = getattr(principal, "boot_id", None)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _invalid("principal.boot_id must be text", check="boot_id")
    if not raw:
        return None
    if "\x00" in raw:
        raise _invalid("principal.boot_id must not contain NUL", check="boot_id")
    return raw


def _plan_not_found(plan_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"plan '{plan_id}' was not found in this project",
        details={"check": "plan_scope", "plan_id": plan_id},
    )


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "DEFAULT_CLAIM_ATTEMPTS",
    "LeaseIdFactory",
    "ScheduleReadyNode",
    "ScheduleReadyNodeUnitOfWork",
    "longest_remaining_paths",
    "select_ready_node",
]
