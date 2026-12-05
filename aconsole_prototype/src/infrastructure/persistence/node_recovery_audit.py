"""Durable audit codec for one H06 manual accepted recovery.

The audit row lives in ``operation_replays`` under the ``node.accept_commit``
operation. It is written in the same writer transaction as the node row and the
request digest is derived from the project, node, commit OID, and report
reference. A repeat with the same digest returns the stored receipt; a changed
digest is refused. This table is deliberately separate from ``gate_receipts``:
manual acceptance records evidence but never fabricates a successful gate.
"""

from __future__ import annotations

import hashlib
from typing import NoReturn

from application.use_cases.recover_node_dto import RecoveryReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.replay_store import ReplayRecord


def request_digest(
    project_id: str,
    node_id: str,
    commit_oid: str,
    report_ref: str,
) -> str:
    """Hash the normalized recovery evidence as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "project_id": project_id,
        "node_id": node_id,
        "commit_oid": commit_oid,
        "report_ref": report_ref,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scope_key(project_id: str, node_id: str) -> str:
    """Encode the audit scope as a canonical JSON tuple, never by concatenation."""
    payload: list[JsonValue] = [project_id, node_id]
    return JsonSerializer.dumps(payload)


def encode_outcome(receipt: RecoveryReceipt) -> str:
    """Render one recovery receipt as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "node_id": receipt.node_id,
        "plan_id": receipt.plan_id,
        "node_key": receipt.node_key,
        "status": receipt.status.value,
        "commit_oid": receipt.commit_oid,
        "report_ref": receipt.report_ref,
        "attempts_used": receipt.attempts_used,
        "max_attempts": receipt.max_attempts,
        "version": receipt.version,
        "accepted_at_epoch_ms": receipt.accepted_at_epoch_ms,
    }
    return JsonSerializer.dumps(payload)


def decode_outcome(record: ReplayRecord) -> RecoveryReceipt:
    """Parse and validate one stored recovery receipt."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        bad_outcome()
    node_id = _text(raw.get("node_id"))
    plan_id = _text(raw.get("plan_id"))
    node_key = _text(raw.get("node_key"))
    commit_oid = _text(raw.get("commit_oid"))
    report_ref = _text(raw.get("report_ref"))
    attempts_used = _integer(raw.get("attempts_used"))
    max_attempts = _integer(raw.get("max_attempts"))
    version = _integer(raw.get("version"))
    accepted_at = _integer(raw.get("accepted_at_epoch_ms"))
    return RecoveryReceipt(
        node_id=node_id,
        plan_id=plan_id,
        node_key=node_key,
        status=_status(raw.get("status")),
        commit_oid=commit_oid,
        report_ref=report_ref,
        attempts_used=attempts_used,
        max_attempts=max_attempts,
        version=version,
        accepted_at_epoch_ms=accepted_at,
    )


def bad_outcome() -> NoReturn:
    """Reject a corrupt audit outcome instead of guessing its fields."""
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="recovery audit outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "recovery_outcome"},
    )


def _text(value: JsonValue | None) -> str:
    if not isinstance(value, str) or not value:
        bad_outcome()
    return value


def _integer(value: JsonValue | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        bad_outcome()
    return value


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
