"""Stable names and small values of the T07 approval boundary."""

from __future__ import annotations

from enum import StrEnum

APPROVAL_HOLD_MS = 540_000


class ApprovalOutcome(StrEnum):
    """How one resolution attempt ended."""

    PENDING = "pending"
    APPLIED = "applied"
    EXISTING = "existing"
    EXPIRED = "expired"


__all__ = ["APPROVAL_HOLD_MS", "ApprovalOutcome"]
