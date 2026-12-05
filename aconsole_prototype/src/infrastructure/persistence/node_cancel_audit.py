"""Durable audit codec for one H18 node cancellation.

The audit row lives in ``operation_replays`` under the ``node.cancel``
operation. It is written in the same writer transaction as the node row and the
attempt update. A repeat for the same node returns the stored snapshot and does
not insert a second audit or stop a worker again.
"""

from __future__ import annotations

import hashlib
from typing import NoReturn

from application.use_cases.cancel_node_dto import NodeSnapshot
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.replay_store import ReplayRecord


def request_digest(project_id: str, node_id: str, expected_version: int) -> str:
    """Hash the normalized cancellation request as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "project_id": project_id,
        "node_id": node_id,
        "expected_version": expected_version,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scope_key(project_id: str, node_id: str) -> str:
    """Encode the audit scope as a canonical JSON tuple, never by concatenation."""
    payload: list[JsonValue] = [project_id, node_id]
    return JsonSerializer.dumps(payload)


def encode_outcome(snapshot: NodeSnapshot) -> str:
    """Render one cancellation snapshot as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "node_id": snapshot.node_id,
        "node_key": snapshot.node_key,
        "plan_id": snapshot.plan_id,
        "status": snapshot.status.value,
        "fence": snapshot.fence,
        "previous_fence": snapshot.previous_fence,
        "attempts_used": snapshot.attempts_used,
        "max_attempts": snapshot.max_attempts,
        "version": snapshot.version,
        "lease_id": snapshot.lease_id,
        "lease_tab_id": snapshot.lease_tab_id,
        "lease_boot_id": snapshot.lease_boot_id,
        "lease_expires_at": snapshot.lease_expires_at,
        "released_attempt_ids": list(snapshot.released_attempt_ids),
        "updated_at_epoch_ms": snapshot.updated_at_epoch_ms,
    }
    return JsonSerializer.dumps(payload)


def decode_outcome(record: ReplayRecord) -> NodeSnapshot:
    """Parse and validate one stored cancellation snapshot."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        bad_outcome()
    return NodeSnapshot(
        node_id=_text(raw.get("node_id")),
        node_key=_text(raw.get("node_key")),
        plan_id=_text(raw.get("plan_id")),
        status=_status(raw.get("status")),
        fence=_integer(raw.get("fence")),
        previous_fence=_integer(raw.get("previous_fence")),
        attempts_used=_integer(raw.get("attempts_used")),
        max_attempts=_integer(raw.get("max_attempts")),
        version=_integer(raw.get("version")),
        lease_id=_optional_text(raw.get("lease_id")),
        lease_tab_id=_optional_text(raw.get("lease_tab_id")),
        lease_boot_id=_optional_text(raw.get("lease_boot_id")),
        lease_expires_at=_timestamp(raw.get("lease_expires_at")),
        released_attempt_ids=_strings(raw.get("released_attempt_ids")),
        updated_at_epoch_ms=_integer(raw.get("updated_at_epoch_ms")),
        changed=False,
        replayed=True,
    )


def bad_outcome() -> NoReturn:
    """Reject a corrupt audit outcome instead of guessing its fields."""
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="cancellation audit outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "cancel_outcome"},
    )


def _text(value: JsonValue | None) -> str:
    if not isinstance(value, str) or not value:
        bad_outcome()
    return value


def _optional_text(value: JsonValue | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        bad_outcome()
    return value


def _integer(value: JsonValue | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        bad_outcome()
    return value


def _timestamp(value: JsonValue | None) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        bad_outcome()
    return float(value)


def _strings(value: JsonValue | None) -> tuple[str, ...]:
    if not isinstance(value, list):
        bad_outcome()
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            bad_outcome()
        result.append(item)
    return tuple(result)


def _status(value: JsonValue | None) -> NodeStatus:
    if not isinstance(value, str):
        bad_outcome()
    try:
        return NodeStatus(value)
    except ValueError:
        bad_outcome()


__all__ = [
    "bad_outcome",
    "decode_outcome",
    "encode_outcome",
    "request_digest",
    "scope_key",
]
