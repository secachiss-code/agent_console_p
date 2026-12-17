from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class QuotaWindowState:
    provider_id: str
    window_kind: str
    utilization_pct: float | None
    """Used share of a confirmed subscription window; ``None`` when there is none."""
    resets_at_epoch_s: float | None = None
