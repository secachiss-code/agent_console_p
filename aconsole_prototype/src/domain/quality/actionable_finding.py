from __future__ import annotations

from dataclasses import dataclass

from domain.quality.finding_enums import FindingCategory, FindingSeverity


@dataclass(frozen=True, slots=True)
class ActionableFinding:
    """Compact diagnostic an agent can act on without a raw compiler dump."""

    tool: str
    category: FindingCategory
    severity: FindingSeverity
    rule: str
    path: str
    line_start: int
    col_start: int
    message: str
    snippet: str = ""
    expected: str | None = None
    actual: str | None = None
    fix_hint: str | None = None
    autofixable: bool = False
