"""Replace one plan node and move its edges inside the project writer.

``ReplaceNode`` is the application boundary for H07. It checks the confirmed
principal, the old node identity, and the replacement draft before any writer
call. The scoped unit of work then performs the whole change in one
``BEGIN IMMEDIATE`` transaction: it creates the replacement node, remaps every
incoming and outgoing edge from the old id to the new id, drops duplicate
endpoints, revalidates the graph (including the parent forest), marks the old
node ``SUPERSEDED``, and advances its fence so a stale execution right can no
longer write. The frozen baseline, the growth counter, and every stored attempt
of the old node stay untouched.

A cycle or any failing row rolls the replacement node, the old status, the
revoked fence, and the edge rewrite back together. A replacement is the legal
operator exit outside the +20% growth cap; this path never calls the addition
counter.
"""

from __future__ import annotations

from dataclasses import replace as replace_dataclass
from typing import final

from application.use_cases.draft_graph_dto import DraftGraph, DraftNode
from application.use_cases.replace_node_dto import ReplacementReceipt
from application.use_cases.replace_node_protocol import (
    Principal,
    ReplaceNodeUnitOfWork,
)
from application.use_cases.save_draft_plan_validation import normalize_draft
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole


@final
class ReplaceNode:
    """Validate one replacement request, then let the scoped writer commit it."""

    def __init__(self, uow: ReplaceNodeUnitOfWork) -> None:
        self._uow: ReplaceNodeUnitOfWork = uow

    async def replace(
        self,
        principal: Principal,
        old_id: str,
        replacement: DraftNode,
    ) -> ReplacementReceipt:
        """Replace ``old_id`` with ``replacement`` and return its receipt."""
        safe_old = _validated_node_id(old_id)
        _authorize_project(principal, self._uow.project_id)
        actor = _confirmed_actor(principal)
        draft = _validated_replacement(replacement)
        return await self._uow.replace_node(safe_old, draft, actor)

    async def execute(
        self,
        principal: Principal,
        old_id: str,
        replacement: DraftNode,
    ) -> ReplacementReceipt:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.replace(principal, old_id, replacement)

    async def replace_node(
        self,
        principal: Principal,
        old_id: str,
        replacement: DraftNode,
    ) -> ReplacementReceipt:
        """Compatibility alias matching the unit-of-work method name."""
        return await self.replace(principal, old_id, replacement)


async def replace(
    principal: Principal,
    old_id: str,
    replacement: DraftNode,
    *,
    uow: ReplaceNodeUnitOfWork,
) -> ReplacementReceipt:
    """Module-level form of :meth:`ReplaceNode.replace`."""
    return await ReplaceNode(uow).replace(principal, old_id, replacement)


def _validated_node_id(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid("old_id must be a non-empty string", check="node_id")
    return value


def _validated_replacement(value: object) -> DraftNode:
    if not isinstance(value, DraftNode):
        raise _invalid("replacement must be a DraftNode", check="draft_node")
    parent_key = _validated_parent_key(value.parent_key)
    neutral = replace_dataclass(value, parent_key=None)
    normalized = normalize_draft(DraftGraph(nodes=(neutral,))).nodes[0]
    if parent_key is None:
        return normalized
    return replace_dataclass(normalized, parent_key=parent_key)


def _validated_parent_key(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid("parent_key must be a non-empty string", check="parent_key")
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot replace a node in project {project_id}",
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
            message="node replacement requires a confirmed HUMAN actor",
            details={"check": "actor"},
        ) from None
    if actor != ActorRole.HUMAN:
        raise AconsoleError(
            code=ErrorCode.ROLE_FORBIDDEN,
            category=ErrorCategory.SECURITY,
            message="Only HUMAN operator can replace a plan node",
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
    "DraftNode",
    "Principal",
    "ReplaceNode",
    "ReplaceNodeUnitOfWork",
    "ReplacementReceipt",
    "replace",
]
