from __future__ import annotations

from dataclasses import dataclass

from domain.quality.finding_wire import FindingWire


@dataclass(frozen=True, slots=True)
class CompressedFindings:
    total: int
    items: tuple[FindingWire, ...]
    suppressed: dict[str, str]
