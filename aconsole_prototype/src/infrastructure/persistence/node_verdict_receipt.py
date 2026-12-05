"""Receipt, job-document, state-hash, and verified-OID checks for H25."""

from __future__ import annotations

from application.use_cases.enqueue_gate_blast import GateReceipt
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.entities.job import Job
from domain.enums.domain_enums import JobStatus
from infrastructure.persistence.node_verdict_errors import (
    gate_failure,
    malformed_receipt,
    receipt_scope,
)


def require_receipt(
    receipt: GateReceipt,
    job: Job,
    job_id: str,
    project_id: str,
) -> tuple[str, str]:
    """Return the verified state hash and OID after all receipt checks pass."""
    receipt_id = receipt_text(receipt, "receipt_id")
    if receipt_text(receipt, "job_id") != job_id:
        receipt_scope(receipt_id, project_id)
    receipt_project = receipt_project_id(receipt)
    if receipt_project and receipt_project != project_id:
        receipt_scope(receipt_id, project_id)
    passed = receipt_passed(receipt)
    expected_status = JobStatus.SUCCEEDED if passed else JobStatus.FAILED
    if job.status is not expected_status:
        gate_failure(
            "job_status",
            f"Gate job '{job_id}' is not terminal for this verdict",
            receipt_id=receipt_id,
            job_status=job.status.value,
        )

    document = job_document(job.result_json)
    verdict = _first_text(document, ("verdict",))
    if passed and verdict not in (None, "passed"):
        gate_failure(
            "verdict",
            f"Gate job '{job_id}' does not carry a passing verdict",
            receipt_id=receipt_id,
            verdict=verdict,
        )
    if not passed and verdict not in (None, "failed", "timeout"):
        gate_failure(
            "verdict",
            f"Gate job '{job_id}' does not carry a failing verdict",
            receipt_id=receipt_id,
            verdict=verdict,
        )

    stored_receipt = _first_text(document, ("receipt_id", "report_ref", "id"))
    if stored_receipt not in (None, receipt_id):
        gate_failure(
            "receipt",
            f"Gate job '{job_id}' stored a different receipt",
            receipt_id=receipt_id,
            stored_receipt_id=stored_receipt,
        )

    verified_oid = receipt_text(receipt, "verified_oid")
    job_oid = _first_text(document, ("verified_oid", "verified_commit_oid"))
    if job_oid not in (None, verified_oid):
        gate_failure(
            "verified_oid",
            f"Gate receipt '{receipt_id}' does not match the verified OID",
            receipt_id=receipt_id,
            stored_verified_oid=job_oid,
            receipt_verified_oid=verified_oid,
        )

    receipt_hash = receipt_state_hash(receipt)
    job_hash = _first_text(document, ("state_hash",))
    if receipt_hash and job_hash and receipt_hash != job_hash:
        gate_failure(
            "state_hash",
            f"Gate receipt '{receipt_id}' does not match the verified tree",
            receipt_id=receipt_id,
            stored_state_hash=job_hash,
            receipt_state_hash=receipt_hash,
        )
    state_hash = receipt_hash or job_hash
    if not state_hash:
        gate_failure(
            "state_hash",
            f"Gate receipt '{receipt_id}' has no verified tree hash",
            receipt_id=receipt_id,
        )
    return state_hash, verified_oid


def receipt_text(receipt: GateReceipt, field: str) -> str:
    """Return one required text field of a receipt-like object."""
    raw: object = getattr(receipt, field, None)
    if not isinstance(raw, str) or not raw:
        malformed_receipt(field)
    return raw


def receipt_project_id(receipt: GateReceipt) -> str:
    """Return the optional project id carried by a receipt-like object."""
    raw: object = getattr(receipt, "project_id", "")
    if raw is None:
        return ""
    if not isinstance(raw, str):
        malformed_receipt("project_id")
    return raw


def receipt_passed(receipt: GateReceipt) -> bool:
    """Return the receipt verdict flag."""
    raw: object = getattr(receipt, "passed", None)
    if not isinstance(raw, bool):
        malformed_receipt("passed")
    return raw


def receipt_state_hash(receipt: GateReceipt) -> str:
    """Read the state hash from the receipt or its I15 key."""
    raw: object = getattr(receipt, "state_hash", None)
    if isinstance(raw, str) and raw:
        return raw
    key: object = getattr(receipt, "key", None)
    if key is not None:
        raw = getattr(key, "state_hash", None)
        if isinstance(raw, str):
            return raw
    return ""


def job_document(result_json: str | None) -> dict[str, JsonValue]:
    """Parse the stored job document, returning an empty map when unreadable."""
    if not result_json:
        return {}
    try:
        raw: object = JsonTextParser(result_json).parse()
    except AconsoleError:
        return {}
    return raw if isinstance(raw, dict) else {}


def _first_text(document: dict[str, JsonValue], keys: tuple[str, ...]) -> str | None:
    sources: list[dict[str, JsonValue]] = [document]
    nested = document.get("receipt")
    if isinstance(nested, dict):
        sources.append(nested)
    for source in sources:
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value:
                return value
    return None


__all__ = [
    "job_document",
    "receipt_passed",
    "receipt_project_id",
    "receipt_state_hash",
    "receipt_text",
    "require_receipt",
]
