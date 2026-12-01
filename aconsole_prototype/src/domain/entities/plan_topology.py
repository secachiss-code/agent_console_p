from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.enums.domain_enums import ActorRole, TopologyPhase
from domain.graph.graph_algorithms import GraphAlgorithms
from domain.policies.scope_policy import ScopePolicy


@dataclass(slots=True)
class PlanTopology:
    plan_id: str
    title: str
    phase: TopologyPhase = TopologyPhase.DRAFT
    baseline_nodes: int = 0
    gross_added: int = 0
    growth_limit_ratio: float = 0.20
    contract_sha256: str | None = None
    gates_sha256: str | None = None
    draft_revision: int = 0

    def freeze(
        self,
        actor: ActorRole,
        items: Sequence[FreezeContractItem],
        edges: Sequence[tuple[str, str]],
    ) -> None:
        """Freeze only after the graph is acyclic and every contract validates."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN operator can freeze plan topology",
            )
        if self.phase == TopologyPhase.FROZEN:
            return
        if self.phase != TopologyPhase.DRAFT:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot freeze plan in phase '{self.phase.value}'",
            )

        node_keys = [item.node_key for item in items]
        if len(node_keys) != len(set(node_keys)):
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message="Duplicate node_key detected in plan topology",
            )

        GraphAlgorithms.validate_acyclic_tarjan(node_keys, edges)

        gates_payload: dict[str, dict[str, list[str]]] = {}
        contract_payload: list[dict[str, object]] = []
        for item in sorted(items, key=lambda contract: contract.node_key):
            ScopePolicy.validate_node_contract(
                node_key=item.node_key,
                level=item.level,
                paths=item.paths,
                parent_paths=item.parent_paths,
                invariants=item.invariants,
                gate_profile=item.gate_profile,
            )
            contract_payload.append(
                {
                    "key": item.node_key,
                    "level": item.level,
                    "paths": list(item.paths),
                    "invariants": item.invariants,
                    "artifact_paths": list(item.artifact_paths),
                }
            )
            if item.gate_profile:
                gates_payload[item.node_key] = {
                    key: list(argv) for key, argv in item.gate_profile.items()
                }

        self.baseline_nodes = len(items)
        self.gross_added = 0
        self.contract_sha256 = hashlib.sha256(
            json.dumps(contract_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.gates_sha256 = hashlib.sha256(
            json.dumps(gates_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.phase = TopologyPhase.FROZEN

    def register_manual_addition(
        self, actor: ActorRole, count: int, is_replacement: bool = False
    ) -> None:
        """+20% growth cap. A superseded replacement does not spend the budget."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Agents cannot mutate frozen topology",
            )
        if self.phase != TopologyPhase.FROZEN or is_replacement:
            return
        max_allowed = int(self.baseline_nodes * self.growth_limit_ratio)
        if (self.gross_added + count) > max_allowed:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message=f"Frozen plan growth limit (+20%, max {max_allowed}) exceeded",
                hint="Use replaceNode (superseded) for broken nodes instead of expanding the graph",
            )
        self.gross_added += count

    def complete(self) -> None:
        if self.phase != TopologyPhase.FROZEN:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message="Only a FROZEN plan can transition to COMPLETED",
            )
        self.phase = TopologyPhase.COMPLETED

    def abort(self, actor: ActorRole) -> None:
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN can abort plan",
            )
        self.phase = TopologyPhase.ABORTED
