from __future__ import annotations

from collections.abc import Sequence

from domain.quality.actionable_finding import ActionableFinding
from domain.quality.compressed_findings import CompressedFindings
from domain.quality.finding_enums import FindingCategory, FindingSeverity
from domain.quality.finding_wire import FindingWire

_CATEGORY_ORDER: dict[FindingCategory, int] = {
    FindingCategory.SYNTAX: 0,
    FindingCategory.TYPING: 1,
    FindingCategory.SECURITY: 2,
    FindingCategory.ARCH: 3,
    FindingCategory.COMPLEXITY: 4,
    FindingCategory.LINT: 5,
}


class FindingCompressor:
    """Cascade sort plus at most three examples of each rule."""

    @staticmethod
    def prioritize_and_compress(
        findings: Sequence[ActionableFinding],
        max_per_rule: int = 3,
        max_total: int = 30,
    ) -> CompressedFindings:
        ordered = sorted(
            findings,
            key=lambda finding: (
                0 if finding.severity == FindingSeverity.ERROR else 1,
                _CATEGORY_ORDER[finding.category],
                finding.path,
                finding.line_start,
            ),
        )
        kept: list[FindingWire] = []
        rule_counts: dict[str, int] = {}
        overflow: dict[str, list[str]] = {}
        for finding in ordered:
            key = f"{finding.tool}:{finding.rule}"
            count = rule_counts.get(key, 0)
            if count < max_per_rule and len(kept) < max_total:
                rule_counts[key] = count + 1
                kept.append(
                    {
                        "tool": finding.tool,
                        "cat": finding.category.value,
                        "sev": finding.severity.value,
                        "rule": finding.rule,
                        "loc": f"{finding.path}:{finding.line_start}:{finding.col_start}",
                        "msg": finding.message,
                        "expected": finding.expected,
                        "actual": finding.actual,
                        "hint": finding.fix_hint,
                        "autofix": finding.autofixable,
                    }
                )
            else:
                overflow.setdefault(key, []).append(f"{finding.path}:{finding.line_start}")
        suppressed: dict[str, str] = {}
        for key, places in overflow.items():
            preview = ", ".join(places[:5])
            suppressed[key] = f"+{len(places)} more ({preview})"
        return CompressedFindings(
            total=len(findings),
            items=tuple(kept),
            suppressed=suppressed,
        )
