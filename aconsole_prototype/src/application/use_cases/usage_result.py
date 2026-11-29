"""The committed projection returned for one applied token usage fact."""

from __future__ import annotations

from dataclasses import dataclass

from application.use_cases.usage_totals import UsageTotals
from domain.policies.pace_verdict import PaceVerdict
from domain.policies.quota_window_state import QuotaWindowState


@dataclass(frozen=True, slots=True)
class UsageResult:
    """Committed totals, the quota window they imply, and the policy verdict."""

    project_id: str
    event_id: str | None
    fingerprint: str
    inserted: bool
    totals: UsageTotals
    quota_state: QuotaWindowState
    verdict: PaceVerdict

    @property
    def event_count(self) -> int:
        return self.totals.event_count

    @property
    def fresh_input_tokens(self) -> int:
        return self.totals.fresh_input_tokens

    @property
    def input_tokens(self) -> int:
        return self.totals.fresh_input_tokens

    @property
    def cache_read_tokens(self) -> int:
        return self.totals.cache_read_tokens

    @property
    def cache_read_pct(self) -> float | None:
        return self.totals.cache_read_pct

    @property
    def cache_write_tokens(self) -> int:
        return self.totals.cache_write_tokens

    @property
    def output_tokens(self) -> int:
        return self.totals.output_tokens

    @property
    def total_tokens(self) -> int:
        return self.totals.total_tokens

    @property
    def window(self) -> QuotaWindowState:
        """Alias for the committed quota window used by ``verdict``."""
        return self.quota_state

    @property
    def aggregate(self) -> UsageTotals:
        """Alias used by consumers that name the projection explicitly."""
        return self.totals


__all__ = ["UsageResult"]
