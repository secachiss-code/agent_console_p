"""Committed project counters returned by the D16 projection.

Fresh input and cache reads remain separate counters. ``cache_read_pct`` is the
share of the whole input (fresh, cache read and cache write) and returns
``None`` when there was no input; the absent share is not invented as 0%.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """Committed counters for one project, before any provider/UI slicing."""

    project_id: str
    event_count: int
    fresh_input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    mcp_calls: int
    mcp_bytes: int
    cost_usd_est: float | None = None

    @property
    def cache_read_pct(self) -> float | None:
        """Cache reads as a share of all input; ``None`` when input is zero."""
        if self.total_input_tokens == 0:
            return None
        return round(self.cache_read_tokens * 100.0 / self.total_input_tokens, 2)

    @property
    def total_input_tokens(self) -> int:
        """All input-side counters without folding cache reads into fresh input."""
        return self.fresh_input_tokens + self.cache_read_tokens + self.cache_write_tokens

    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.output_tokens


__all__ = ["UsageTotals"]
