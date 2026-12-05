"""Value objects returned by the S07 integration apply."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from application.use_cases.preview_integration_dto import IntegrationPreview

type Status = Literal["succeeded", "outcome_unknown"]
type Failure = Literal["audit_failed"]


@dataclass(frozen=True, slots=True)
class IntegrationOids:
    """The exact commits currently named by the source and the target ref."""

    source_oid: str
    target_oid: str


@dataclass(frozen=True, slots=True)
class IntegrationResult:
    """The confirmed versions stored after one successful Git CAS."""

    preview_id: str
    project_id: str
    session_id: str
    target_ref: str
    preview_source_oid: str
    preview_target_oid: str
    confirmed_source_oid: str
    confirmed_target_oid: str
    audit_id: str
    status: Status = "succeeded"
    reason: Failure | None = None


def integration_result(
    preview: IntegrationPreview,
    *,
    audit_id: str,
    status: Status = "succeeded",
    reason: Failure | None = None,
) -> IntegrationResult:
    """Build the confirmed result for one already-applied preview."""
    return IntegrationResult(
        preview_id=preview.preview_id,
        project_id=preview.project_id,
        session_id=preview.session_id,
        target_ref=preview.expected_target_ref,
        preview_source_oid=preview.source_oid,
        preview_target_oid=preview.target_oid,
        confirmed_source_oid=preview.source_oid,
        confirmed_target_oid=preview.source_oid,
        audit_id=audit_id,
        status=status,
        reason=reason,
    )


__all__ = [
    "Failure",
    "IntegrationOids",
    "IntegrationResult",
    "Status",
    "integration_result",
]
