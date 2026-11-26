from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class QuotaWindowState:
    provider_id: str
    window_kind: str
    utilization_pct: float
    resets_at_epoch_s: float | None = None
