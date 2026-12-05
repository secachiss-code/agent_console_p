"""Value objects returned by the S08 integration preview."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IntegrationSnapshot:
    """The exact commits and diff captured by one trusted Git read."""

    source_oid: str
    target_oid: str
    diff: str


@dataclass(frozen=True, slots=True)
class IntegrationPreview:
    """Stored first phase of one integration, ready for S07 freshness checks."""

    source_oid: str
    target_oid: str
    diff_ref: str
    preview_id: str = ""
    project_id: str = ""
    session_id: str = ""
    expected_target_ref: str = ""
    expires_at_ms: int = 0

    def is_expired(self, now_ms: int) -> bool:
        """Return true when S07 must not use this preview."""
        return now_ms >= self.expires_at_ms


__all__ = ["IntegrationPreview", "IntegrationSnapshot"]
