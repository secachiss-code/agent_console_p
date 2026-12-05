"""Validation shared by the H05 step submission boundary."""

from __future__ import annotations

from application.use_cases.claim_node import Principal
from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import L2StepCursor


def validated_attempt_id(value: object) -> str:
    return required_id(value, "attempt_id")


def validated_request_id(value: object) -> str:
    return required_id(value, "request_id")


def validated_fence(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise invalid("fence must be a non-negative integer", check="fence")
    return value


def validated_submission(body: object) -> StepSubmission:
    if not isinstance(body, StepSubmission):
        raise invalid("body must be a StepSubmission", check="body")
    step = _step(body.step)
    delta = _required_digest(body.delta_sha256, "delta_sha256")
    receipt = _optional_digest(body.receipt_hash, "receipt_hash")
    return StepSubmission(step=step, delta_sha256=delta, receipt_hash=receipt)


def authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot submit a step in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def lease_owner(principal: Principal) -> tuple[str, str | None]:
    return _required_tab(principal), _optional_boot(principal)


def required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(f"{field} must be a non-empty string", check=field)
    return value


def invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


def _step(value: object) -> L2StepCursor:
    if isinstance(value, L2StepCursor):
        return value
    if isinstance(value, str):
        try:
            return L2StepCursor(value)
        except ValueError:
            pass
    raise invalid("step must be one of spec, patch, test, verify", check="step")


def _required_digest(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(f"{field} must be a non-empty string", check=field)
    return value


def _optional_digest(value: object, field: str) -> str | None:
    if value is None:
        return None
    return _required_digest(value, field)


def _required_tab(principal: Principal) -> str:
    raw: object = getattr(principal, "tab_id", None)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise invalid("principal.tab_id must be a non-empty string", check="tab")
    return raw


def _optional_boot(principal: Principal) -> str | None:
    raw: object = getattr(principal, "boot_id", None)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise invalid("principal.boot_id must be text", check="boot_id")
    if not raw:
        return None
    if "\x00" in raw:
        raise invalid("principal.boot_id must not contain NUL", check="boot_id")
    return raw


__all__ = [
    "authorize_project",
    "invalid",
    "lease_owner",
    "required_id",
    "validated_attempt_id",
    "validated_fence",
    "validated_request_id",
    "validated_submission",
]
