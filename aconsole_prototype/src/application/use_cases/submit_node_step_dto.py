"""Input values for one idempotent L2 step submission.

The block sequence, previous hash, and attempt contract are derived from the
stored attempt. A caller supplies only the cursor step and the hashes of the
step result, so the same request can be replayed after a restart without
recomputing the chain.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import L2StepCursor


@dataclass(frozen=True, slots=True)
class StepSubmission:
    """One validated L2 block payload before it is bound to an attempt."""

    step: L2StepCursor
    delta_sha256: str
    receipt_hash: str | None = None

    @property
    def delta(self) -> str:
        """Alias used by callers that name the block delta ``delta``."""
        return self.delta_sha256

    @property
    def receipt(self) -> str | None:
        """Alias used by callers that name the gate pointer ``receipt``."""
        return self.receipt_hash


__all__ = ["StepSubmission"]
