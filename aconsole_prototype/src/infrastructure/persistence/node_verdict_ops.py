"""Commit one H25 gate verdict inside the writer transaction.

The replay row is read before the node, attempt, and fence checks, so an exact
repeat returns its first application after a restart. A new receipt reloads the
scoped node, its current running attempt, and the gate job. The receipt must
carry the job's verified state hash and OID. The domain transition and the
attempt closure are persisted together with the replay row.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.apply_gate_verdict_dto import VerdictApplication
from application.use_cases.enqueue_gate_blast import GateReceipt
from domain.enums.domain_enums import AttemptStatus
from infrastructure.persistence.job_access import load_job
from infrastructure.persistence.node_verdict_checks import (
    require_attempt,
    require_fence,
    require_job,
    require_node_status,
)
from infrastructure.persistence.node_verdict_errors import replay_conflict
from infrastructure.persistence.node_verdict_load import load_attempt, load_node
from infrastructure.persistence.node_verdict_outcome import (
    decode_outcome,
    encode_outcome,
)
from infrastructure.persistence.node_verdict_persist import (
    persist_attempt,
    persist_node,
)
from infrastructure.persistence.node_verdict_receipt import (
    receipt_passed,
    require_receipt,
)
from infrastructure.persistence.node_verdict_replay import (
    receipt_id,
    request_digest,
    scope_key,
)
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.replay_store import insert_replay, load_replay

_OPERATION = "node.apply_gate_verdict"


def apply_gate_verdict(
    connection: sqlite3.Connection,
    project_id: str,
    job_id: str,
    node_id: str,
    attempt_id: str,
    fence: int,
    receipt: GateReceipt,
) -> VerdictApplication:
    """Apply ``receipt`` to the current attempt or return its first replay."""
    receipt_key = receipt_id(receipt)
    scope = scope_key(project_id, node_id, attempt_id)
    digest = request_digest(job_id, fence, receipt)
    replay = load_replay(connection, _OPERATION, scope, receipt_key)
    if replay is not None:
        if replay.request_digest != digest:
            replay_conflict(receipt_key)
        return decode_outcome(replay)

    node = load_node(connection, project_id, node_id)
    attempt = load_attempt(connection, attempt_id)
    require_fence(node, fence)
    require_attempt(attempt, node)
    require_node_status(node)
    job = require_job(load_job(connection, job_id, project_id), job_id)
    state_hash, verified_oid = require_receipt(receipt, job, job_id, project_id)
    passed = receipt_passed(receipt)

    stamp = now_ms()
    previous_status = node.status
    previous_attempt = attempt.status
    expected_version = node.version
    node.handle_blast_verdict(passed)
    node.updated_at_epoch_ms = stamp
    persist_attempt(connection, attempt, passed, verified_oid, stamp)
    persist_node(connection, node, expected_version, previous_status, stamp)

    result = VerdictApplication(
        job_id=job_id,
        receipt_id=receipt_key,
        node_id=node.node_id,
        attempt_id=attempt.attempt_id,
        fence=fence,
        previous_status=previous_status,
        status=node.status,
        previous_attempt_status=previous_attempt,
        attempt_status=AttemptStatus.PASSED if passed else AttemptStatus.FAILED,
        passed=passed,
        verified_oid=verified_oid,
        state_hash=state_hash,
        node_key=node.node_key,
        plan_id=node.plan_id,
        version=node.version,
        updated_at_epoch_ms=stamp,
    )
    insert_replay(
        connection,
        _OPERATION,
        scope,
        receipt_key,
        digest,
        encode_outcome(result),
        stamp,
    )
    return result


__all__ = ["apply_gate_verdict"]
