"""Input validation for the H25 gate-verdict application.

The writer repeats every scope check inside the transaction. These helpers
reject malformed identifiers, fences, and receipts before the writer is called,
so a bad command cannot reserve a replay row or touch the plan graph.
"""

from __future__ import annotations

from typing import NoReturn

from application.use_cases.enqueue_gate_blast import GateReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def validated_identifier(value: object, field: str) -> str:
    """Return one non-empty identifier without NUL characters."""
    if not isinstance(value, str) or not value or "\x00" in value:
        _invalid(f"{field} must be a non-empty string", check=field)
    return value


def validated_fence(value: object) -> int:
    """Return one non-negative integer fence token."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _invalid("fence must be a non-negative integer", check="fence")
    return value


def validated_receipt(receipt: GateReceipt) -> GateReceipt:
    """Check the receipt fields the writer relies on before crossing layers."""
    _ = _required_text(getattr(receipt, "receipt_id", None), "receipt_id")
    _ = _required_text(getattr(receipt, "job_id", None), "job_id")
    _ = _required_text(getattr(receipt, "verified_oid", None), "verified_oid")
    passed: object = getattr(receipt, "passed", None)
    if not isinstance(passed, bool):
        _invalid("receipt.passed must be a boolean", check="receipt")
    project: object = getattr(receipt, "project_id", "")
    if project is not None and not isinstance(project, str):
        _invalid("receipt.project_id must be text", check="receipt")
    state_hash: object = getattr(receipt, "state_hash", None)
    if state_hash is not None and not isinstance(state_hash, str):
        _invalid("receipt.state_hash must be text", check="receipt")
    return receipt


def authorize_receipt(project_id: str, receipt: GateReceipt) -> None:
    """Refuse a receipt already marked as belonging to another project."""
    raw: object = getattr(receipt, "project_id", "")
    if isinstance(raw, str) and raw and raw != project_id:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"gate receipt '{getattr(receipt, 'receipt_id', '')}' is not in this project",
            details={
                "check": "receipt_scope",
                "project_id": project_id,
                "receipt_project_id": raw,
            },
        )


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        _invalid(f"receipt.{field} must be a non-empty string", check="receipt")
    return value


def _invalid(message: str, *, check: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = [
    "authorize_receipt",
    "validated_fence",
    "validated_identifier",
    "validated_receipt",
]
