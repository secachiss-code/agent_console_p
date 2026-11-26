from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import QuotaSeverity


@dataclass(frozen=True, slots=True)
class PaceVerdict:
    severity: QuotaSeverity
    should_reroute: bool
    fallback_provider: str | None
    reason: str
