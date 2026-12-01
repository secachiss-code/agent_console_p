"""Durable receipt codec for the H24 draft replay."""

from __future__ import annotations

from typing import NoReturn

from application.use_cases.draft_graph_dto import DraftReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.persistence.replay_store import ReplayRecord


def encode_outcome(receipt: DraftReceipt) -> str:
    """Render one receipt as canonical JSON UTF-8."""
    node_ids: list[JsonValue] = []
    for key, node_id in receipt.node_ids:
        node_ids.append([key, node_id])
    edges: list[JsonValue] = []
    for source, target in receipt.edges:
        edges.append([source, target])
    payload: dict[str, JsonValue] = {
        "plan_id": receipt.plan_id,
        "request_id": receipt.request_id,
        "revision": receipt.revision,
        "node_ids": node_ids,
        "edges": edges,
    }
    return JsonSerializer.dumps(payload)


def decode_outcome(record: ReplayRecord) -> DraftReceipt:
    """Parse and validate one stored replay outcome."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        bad_outcome()
    plan_id = raw.get("plan_id")
    request_id = raw.get("request_id")
    revision = raw.get("revision")
    if not isinstance(plan_id, str) or not plan_id:
        bad_outcome()
    if not isinstance(request_id, str) or not request_id:
        bad_outcome()
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        bad_outcome()
    node_ids = _pairs(raw.get("node_ids"))
    edges = _pairs(raw.get("edges"))
    return DraftReceipt(
        plan_id=plan_id,
        request_id=request_id,
        revision=revision,
        node_ids=node_ids,
        edges=edges,
    )


def _pairs(value: JsonValue) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, list):
        bad_outcome()
    pairs: list[tuple[str, str]] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 2:
            bad_outcome()
        left, right = item
        if not isinstance(left, str) or not isinstance(right, str):
            bad_outcome()
        if not left or not right:
            bad_outcome()
        pairs.append((left, right))
    return tuple(pairs)


def bad_outcome() -> NoReturn:
    """Reject a corrupt replay outcome instead of guessing its fields."""
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="draft replay outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "replay_outcome"},
    )


__all__ = ["bad_outcome", "decode_outcome", "encode_outcome"]
