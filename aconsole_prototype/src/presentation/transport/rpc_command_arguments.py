"""Translate decoded command DTOs into application use-case arguments.

The router decodes one request into the method's msgspec DTO. These helpers
keep that typed boundary: each builder reads only the DTO fields that belong to
its method and converts them to the values the application handler expects.
"""

from __future__ import annotations

from collections.abc import Callable

from application.use_cases.draft_graph_dto import DraftNode
from contracts.command_dto import (
    ApprovalDecideParams,
    ApproveVerifyingParams,
    FreezeParams,
    IntegrateParams,
    IntegratePreviewParams,
    PlanIdParams,
    SupersedeParams,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_edge import PlanEdge
from domain.enums.domain_enums import ApprovalDecision

type Arguments = tuple[object, ...]
type ArgumentBuilder = Callable[[object], Arguments]


def _as[T](params: object, expected: type[T]) -> T:
    if not isinstance(params, expected):
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"params must be {expected.__name__}",
            details={"check": "params"},
        )
    return params


def field_args(*names: str) -> ArgumentBuilder:
    """Build an argument producer for fields read from a decoded DTO."""
    return lambda params: tuple(getattr(params, name) for name in names)


def freeze_args(params: object) -> Arguments:
    decoded = _as(params, FreezeParams)
    items = tuple(
        FreezeContractItem(
            item.node_key,
            item.level,
            item.paths,
            item.parent_paths,
        )
        for item in decoded.items
    )
    edges = tuple(PlanEdge(source, target) for source, target in decoded.edges)
    return decoded.plan_id, items, edges


def preview_args(params: object) -> Arguments:
    decoded = _as(params, IntegratePreviewParams)
    target = decoded.expected_target_ref or decoded.target_oid or decoded.source_oid
    return decoded.session_id, target


def integrate_args(params: object) -> Arguments:
    decoded = _as(params, IntegrateParams)
    preview_id = decoded.preview_id or decoded.source_oid
    return preview_id, decoded.confirm_token


def complete_args(params: object) -> Arguments:
    decoded = _as(params, PlanIdParams)
    return decoded.plan_id, decoded.expected_revision


def supersede_args(params: object) -> Arguments:
    decoded = _as(params, SupersedeParams)
    replacement = DraftNode(
        key=decoded.replacement_node_id,
        level=decoded.replacement_level,
        paths=decoded.replacement_paths,
        parent_key=decoded.replacement_parent_key,
    )
    return decoded.node_id, replacement


def approve_args(params: object) -> Arguments:
    decoded = _as(params, ApproveVerifyingParams)
    return decoded.node_id, decoded.receipt_id, decoded.expected_hash


def decision_args(params: object) -> Arguments:
    decoded = _as(params, ApprovalDecideParams)
    try:
        choice = ApprovalDecision(decoded.decision)
    except TypeError, ValueError:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="decision is not a known approval choice",
            details={"check": "decision"},
        ) from None
    return decoded.approval_id, decoded.nonce, choice


__all__ = [
    "ArgumentBuilder",
    "Arguments",
    "approve_args",
    "complete_args",
    "decision_args",
    "field_args",
    "freeze_args",
    "integrate_args",
    "preview_args",
    "supersede_args",
]
