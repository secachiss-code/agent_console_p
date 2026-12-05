"""Replay keys and request digests for one H25 receipt application."""

from __future__ import annotations

from application.use_cases.enqueue_gate_blast import GateReceipt
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.persistence.node_verdict_errors import malformed_receipt
from infrastructure.persistence.node_verdict_receipt import (
    receipt_passed,
    receipt_text,
)


def scope_key(project_id: str, node_id: str, attempt_id: str) -> str:
    """Build the canonical attempt scope of one verdict application."""
    payload: list[JsonValue] = [project_id, node_id, attempt_id]
    return JsonSerializer.dumps(payload)


def request_digest(job_id: str, fence: int, receipt: GateReceipt) -> str:
    """Build the canonical payload digest of one verdict application."""
    payload: dict[str, JsonValue] = {
        "job_id": job_id,
        "fence": fence,
        "receipt_id": receipt_text(receipt, "receipt_id"),
        "verified_oid": receipt_verified_oid(receipt),
        "passed": receipt_passed(receipt),
    }
    return JsonSerializer.dumps(payload)


def receipt_id(receipt: GateReceipt) -> str:
    """Return the receipt id used as the replay request id."""
    return receipt_text(receipt, "receipt_id")


def receipt_verified_oid(receipt: GateReceipt) -> str:
    """Return the OID actually verified by I15."""
    raw: object = getattr(receipt, "verified_oid", None)
    if not isinstance(raw, str) or not raw:
        malformed_receipt("verified_oid")
    return raw


__all__ = [
    "receipt_id",
    "receipt_verified_oid",
    "request_digest",
    "scope_key",
]
