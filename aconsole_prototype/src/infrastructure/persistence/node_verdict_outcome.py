"""Encode and decode the committed H25 verdict application.

The stored document is the replay outcome of one receipt on one attempt. It
keeps the receipt, state hash, verified OID, both previous statuses, and the
committed version, so a repeat can return the first result without reopening
the transition.
"""

from __future__ import annotations

from typing import NoReturn

from application.use_cases.apply_gate_verdict_dto import VerdictApplication
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.replay_store import ReplayRecord


def encode_outcome(result: VerdictApplication) -> str:
    """Render one committed application as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "job_id": result.job_id,
        "receipt_id": result.receipt_id,
        "node_id": result.node_id,
        "node_key": result.node_key,
        "plan_id": result.plan_id,
        "attempt_id": result.attempt_id,
        "fence": result.fence,
        "previous_status": result.previous_status.value,
        "status": result.status.value,
        "previous_attempt_status": result.previous_attempt_status.value,
        "attempt_status": result.attempt_status.value,
        "passed": result.passed,
        "verified_oid": result.verified_oid,
        "state_hash": result.state_hash,
        "version": result.version,
        "updated_at_epoch_ms": result.updated_at_epoch_ms,
    }
    return JsonSerializer.dumps(payload)


def decode_outcome(record: ReplayRecord) -> VerdictApplication:
    """Parse one stored application and mark it as a replay."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        _bad_outcome()
    job_id = _text(raw, "job_id")
    receipt_id = _text(raw, "receipt_id")
    node_id = _text(raw, "node_id")
    attempt_id = _text(raw, "attempt_id")
    node_key = _optional_text(raw, "node_key")
    plan_id = _optional_text(raw, "plan_id")
    fence = _integer(raw, "fence")
    version = _integer(raw, "version")
    updated = _optional_integer(raw, "updated_at_epoch_ms")
    passed = raw.get("passed")
    if not isinstance(passed, bool):
        _bad_outcome()
    return VerdictApplication(
        job_id=job_id,
        receipt_id=receipt_id,
        node_id=node_id,
        attempt_id=attempt_id,
        fence=fence,
        previous_status=_node_status(raw, "previous_status"),
        status=_node_status(raw, "status"),
        previous_attempt_status=_attempt_status(raw, "previous_attempt_status"),
        attempt_status=_attempt_status(raw, "attempt_status"),
        passed=passed,
        verified_oid=_text(raw, "verified_oid"),
        state_hash=_text(raw, "state_hash"),
        node_key=node_key,
        plan_id=plan_id,
        version=version,
        updated_at_epoch_ms=0 if updated is None else updated,
        replayed=True,
    )


def _text(raw: dict[str, JsonValue], field: str) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value:
        _bad_outcome()
    return value


def _optional_text(raw: dict[str, JsonValue], field: str) -> str:
    value = raw.get(field)
    return value if isinstance(value, str) else ""


def _integer(raw: dict[str, JsonValue], field: str) -> int:
    value = raw.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        _bad_outcome()
    return value


def _optional_integer(raw: dict[str, JsonValue], field: str) -> int | None:
    value = raw.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        _bad_outcome()
    return value


def _node_status(raw: dict[str, JsonValue], field: str) -> NodeStatus:
    try:
        return NodeStatus(_text(raw, field))
    except ValueError:
        _bad_outcome()


def _attempt_status(raw: dict[str, JsonValue], field: str) -> AttemptStatus:
    try:
        return AttemptStatus(_text(raw, field))
    except ValueError:
        _bad_outcome()


def _bad_outcome() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="gate verdict replay outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "replay_outcome"},
    )


__all__ = ["decode_outcome", "encode_outcome"]
