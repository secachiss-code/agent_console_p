"""Freeze a validated draft plan through the project unit of work.

``FreezePlan`` is the application boundary for H01. It checks the confirmed
principal, the project scope, and the actor role before any writer call. The
unit of work loads the draft and calls :func:`prepare_frozen_plan` inside the
project writer transaction, so :meth:`PlanTopology.freeze` and the saved graph
share one commit. A rejected contract or a failure on the last edge therefore
leaves the stored draft untouched.

A plan that is already frozen is returned as the same snapshot. A repeat does
not apply new contracts, edges, or baseline values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, TopologyPhase
from domain.policies.scope_policy import ScopePolicy


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def actor(self) -> ActorRole:
        """The effective domain role of the caller."""
        ...


class FreezePlanUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def freeze(
        self,
        plan_id: str,
        actor: ActorRole,
        items: tuple[FreezeContractItem, ...],
        edges: tuple[PlanEdge, ...],
    ) -> FrozenPlan:
        """Load the draft, freeze it, and persist one committed snapshot."""
        ...


class FreezePlanPublisher(Protocol):
    """An optional post-commit notification port."""

    async def plan_frozen(self, plan: FrozenPlan) -> None:
        """Publish one committed freeze."""
        ...


@dataclass(frozen=True, slots=True)
class FrozenPlan:
    """The committed topology, contracts, and graph of one frozen plan."""

    topology: PlanTopology
    nodes: tuple[PlanNode, ...]
    edges: tuple[PlanEdge, ...]
    project_id: str
    frozen_at_epoch_ms: int | None

    @property
    def plan_id(self) -> str:
        return self.topology.plan_id

    @property
    def phase(self) -> TopologyPhase:
        return self.topology.phase

    @property
    def baseline_nodes(self) -> int:
        return self.topology.baseline_nodes

    @property
    def contract_sha256(self) -> str | None:
        return self.topology.contract_sha256

    @property
    def gates_sha256(self) -> str | None:
        return self.topology.gates_sha256


@final
class FreezePlan:
    """Validate one freeze request, then let the scoped writer commit it."""

    def __init__(
        self,
        uow: FreezePlanUnitOfWork,
        publisher: FreezePlanPublisher | None = None,
    ) -> None:
        self._uow: FreezePlanUnitOfWork = uow
        self._publisher: FreezePlanPublisher | None = publisher

    async def execute(
        self,
        principal: Principal,
        plan_id: str,
        items: tuple[FreezeContractItem, ...],
        edges: tuple[PlanEdge, ...],
    ) -> FrozenPlan:
        """Freeze ``plan_id`` for ``principal`` and return the committed snapshot."""
        safe_plan_id = _validated_plan_id(plan_id)
        _authorize_project(principal, self._uow.project_id)
        actor = _confirmed_actor(principal)
        frozen = await self._uow.freeze(safe_plan_id, actor, items, edges)
        if self._publisher is not None:
            await self._publisher.plan_frozen(frozen)
        return frozen


def prepare_frozen_plan(
    plan: PlanAggregate,
    actor: ActorRole,
    items: Sequence[FreezeContractItem],
    edges: Sequence[PlanEdge],
) -> PlanAggregate:
    """Freeze ``plan`` in memory after checking its draft node identities."""
    _validate_paths(items)
    contracts = _contracts_for_draft(plan, items)
    key_edges = _key_edges(plan, edges)
    plan.topology.freeze(actor, items, key_edges)
    updated_nodes = tuple(_with_contract(node, contracts[node.node_key]) for node in plan.nodes)
    return replace(plan, nodes=updated_nodes, edges=tuple(edges))


def _validate_paths(items: Sequence[FreezeContractItem]) -> None:
    """Reject a parent component in every declared node perimeter."""
    for item in items:
        for path in item.paths:
            _ = ScopePolicy.normalize_prefix(path)


def _contracts_for_draft(
    plan: PlanAggregate,
    items: Sequence[FreezeContractItem],
) -> Mapping[str, FreezeContractItem]:
    by_key = plan.nodes_by_key
    contracts: dict[str, FreezeContractItem] = {}
    for item in items:
        contracts[item.node_key] = item
    missing = tuple(sorted(set(by_key) - set(contracts)))
    unknown = tuple(sorted(set(contracts) - set(by_key)))
    if missing or unknown:
        raise _invalid(
            f"freeze contracts do not match draft plan '{plan.plan_id}'",
            check="contract_node_keys",
            missing=missing,
            unknown=unknown,
        )
    for node_key, item in contracts.items():
        node = by_key[node_key]
        if node.level != item.level:
            raise _invalid(
                f"contract level for node '{node_key}' does not match draft",
                check="contract_level",
                node_key=node_key,
                expected=node.level,
                observed=item.level,
            )
    return contracts


def _key_edges(plan: PlanAggregate, edges: Sequence[PlanEdge]) -> tuple[tuple[str, str], ...]:
    by_id = plan.nodes_by_id
    unknown: set[str] = set()
    key_edges: list[tuple[str, str]] = []
    for edge in edges:
        source = by_id.get(edge.src_node_id)
        target = by_id.get(edge.dst_node_id)
        if source is None:
            unknown.add(edge.src_node_id)
        if target is None:
            unknown.add(edge.dst_node_id)
        if source is not None and target is not None:
            key_edges.append((source.node_key, target.node_key))
    if unknown:
        names = tuple(sorted(unknown))
        raise _invalid(
            f"freeze edge references a node outside plan '{plan.plan_id}'",
            check="edge_endpoint",
            unknown=names,
        )
    return tuple(key_edges)


def _with_contract(node: PlanNode, contract: FreezeContractItem) -> PlanNode:
    return replace(
        node,
        level=contract.level,
        paths=tuple(contract.paths),
        invariants=contract.invariants,
        gate_profile=contract.gate_profile,
        artifact_paths=tuple(contract.artifact_paths),
    )


def _validated_plan_id(plan_id: str) -> str:
    if not plan_id or "\x00" in plan_id:
        raise _invalid("plan_id must be a non-empty string", check="plan_id")
    return plan_id


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot freeze a plan in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _confirmed_actor(principal: Principal) -> ActorRole:
    raw: object = getattr(principal, "actor", None)
    try:
        actor = ActorRole(raw)
    except TypeError, ValueError:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="freeze requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can freeze plan topology",
            details={"check": "actor", "actor": actor.value},
        )
    return actor


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "FreezePlan",
    "FreezePlanPublisher",
    "FreezePlanUnitOfWork",
    "FrozenPlan",
    "Principal",
    "prepare_frozen_plan",
]
