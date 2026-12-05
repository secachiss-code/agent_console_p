"""Durable audit codec for one H15 plan completion.

The audit row lives in ``operation_replays`` under the ``plan.complete``
operation. It is written in the same writer transaction as the terminal
topology phase, so a repeated completion returns the first phase without
inserting a second receipt.
"""

from __future__ import annotations

import hashlib
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import TopologyPhase
from infrastructure.persistence.replay_store import ReplayRecord


def request_digest(project_id: str, plan_id: str, expected_revision: int) -> str:
    """Hash the normalized completion request as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "project_id": project_id,
        "plan_id": plan_id,
        "expected_revision": expected_revision,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scope_key(project_id: str, plan_id: str) -> str:
    """Encode the audit scope as a canonical JSON tuple, never by concatenation."""
    payload: list[JsonValue] = [project_id, plan_id]
    return JsonSerializer.dumps(payload)


def encode_outcome(
    plan_id: str,
    phase: TopologyPhase,
    revision: int,
    completed_at_epoch_ms: int,
) -> str:
    """Render one completion outcome as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "plan_id": plan_id,
        "phase": phase.value,
        "revision": revision,
        "completed_at_epoch_ms": completed_at_epoch_ms,
    }
    return JsonSerializer.dumps(payload)


def decode_phase(record: ReplayRecord) -> TopologyPhase:
    """Read and validate the terminal phase from one stored completion audit."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        bad_outcome()
    plan_id = raw.get("plan_id")
    phase = raw.get("phase")
    revision = raw.get("revision")
    completed_at = raw.get("completed_at_epoch_ms")
    if not isinstance(plan_id, str) or not plan_id:
        bad_outcome()
    if not isinstance(phase, str):
        bad_outcome()
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        bad_outcome()
    if isinstance(completed_at, bool) or not isinstance(completed_at, int) or completed_at < 0:
        bad_outcome()
    try:
        parsed = TopologyPhase(phase)
    except ValueError:
        bad_outcome()
    if parsed is not TopologyPhase.COMPLETED:
        bad_outcome()
    return parsed


def bad_outcome() -> NoReturn:
    """Reject a corrupt audit outcome instead of guessing its fields."""
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="plan completion audit outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "complete_outcome"},
    )


__all__ = [
    "bad_outcome",
    "decode_phase",
    "encode_outcome",
    "request_digest",
    "scope_key",
]
