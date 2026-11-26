from __future__ import annotations

from domain.quality.actionable_finding import ActionableFinding
from domain.quality.finding_compressor import FindingCompressor
from domain.quality.finding_enums import FindingCategory, FindingSeverity


def test_compressor_keeps_three_examples_per_rule() -> None:
    findings = tuple(
        ActionableFinding(
            tool="ruff",
            category=FindingCategory.LINT,
            severity=FindingSeverity.ERROR,
            rule="E501",
            path=f"a{index}.py",
            line_start=index,
            col_start=1,
            message="long",
        )
        for index in range(1, 6)
    )
    packed = FindingCompressor.prioritize_and_compress(findings)
    assert len(packed.items) == 3
    assert "ruff:E501" in packed.suppressed
