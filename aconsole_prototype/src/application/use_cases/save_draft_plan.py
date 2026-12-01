"""Save one validated draft plan graph through a revision compare-and-set.

``SaveDraftPlan`` is the application boundary for H24. It checks the confirmed
principal, the plan and request identities, and the expected draft revision
before any writer call. The graph is normalized first: duplicate keys, unknown
edge endpoints, dependency cycles, and parent cycles are rejected without
touching the stored plan.

The scoped unit of work then looks for a durable replay before the revision
comparison. A repeated ``request_id`` with the same digest returns the first
receipt, including after a daemon restart. A new request is written together
with the next draft revision and its receipt in one writer transaction, so a
failure on the last node or edge leaves both the graph and the replay absent.
An outdated ``expected_revision`` receives the canonical optimistic conflict.
"""

from __future__ import annotations

from typing import final

from application.use_cases.draft_graph_dto import (
    DraftEdge,
    DraftGraph,
    DraftNode,
    DraftReceipt,
)
from application.use_cases.draft_graph_payload import request_digest
from application.use_cases.save_draft_plan_protocol import Principal, SaveDraftUnitOfWork
from application.use_cases.save_draft_plan_validation import (
    normalize_draft,
    validated_actor_id,
    validated_expected_revision,
    validated_plan_id,
    validated_request_id,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class SaveDraftPlan:
    """Validate one draft save, then let the scoped writer commit it."""

    def __init__(self, uow: SaveDraftUnitOfWork) -> None:
        self._uow: SaveDraftUnitOfWork = uow

    async def execute(
        self,
        principal: Principal,
        plan_id: str,
        request_id: str,
        expected_revision: int,
        draft: DraftGraph,
    ) -> DraftReceipt:
        """Save ``draft`` only while the stored draft revision still matches."""
        safe_plan_id = validated_plan_id(plan_id)
        safe_request_id = validated_request_id(request_id)
        expected = validated_expected_revision(expected_revision)
        actor_id = _principal_actor_id(principal)
        _authorize_project(principal, self._uow.project_id)
        normalized = normalize_draft(draft)
        digest = request_digest(expected, normalized)
        return await self._uow.save_draft_if_current(
            safe_plan_id,
            expected,
            normalized.nodes,
            normalized.edges,
            request_id=safe_request_id,
            request_digest=digest,
            actor_id=actor_id,
        )


def _principal_actor_id(principal: Principal) -> str:
    raw: object = getattr(principal, "actor_id", None)
    if raw is None:
        raw = getattr(principal, "actor", None)
        raw = getattr(raw, "value", raw)
    return validated_actor_id(raw)


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot save a draft in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


__all__ = [
    "DraftEdge",
    "DraftGraph",
    "DraftNode",
    "DraftReceipt",
    "Principal",
    "SaveDraftPlan",
    "SaveDraftUnitOfWork",
]
