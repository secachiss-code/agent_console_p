"""I16: normalize analyzer documents into ActionableFinding values."""

from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.quality.actionable_finding import ActionableFinding
from domain.quality.finding_enums import FindingCategory, FindingSeverity
from infrastructure.quality.diagnostic_decode import MALFORMED_KIND, UNKNOWN_KIND
from infrastructure.quality.diagnostic_fixtures import (
    BROKEN_ANALYZER_DOCUMENT,
    BROKEN_ANALYZER_ORIGIN,
    DIAGNOSTIC_FIXTURES,
    EMPTY_ANALYZER_DOCUMENT,
    EMPTY_ANALYZER_ORIGIN,
    UNKNOWN_ANALYZER_DOCUMENT,
    UNKNOWN_ANALYZER_ORIGIN,
    DiagnosticFixture,
    FindingIdentity,
)
from infrastructure.quality.finding_parser import FindingParser

_FORMAT_MARK = {
    "ruff": "--output-format json",
    "cargo": "--message-format=json",
    "dotnet": "--report",
    "tsc": "--pretty false",
}


def _identity(finding: ActionableFinding) -> FindingIdentity:
    return (
        finding.tool,
        finding.category,
        finding.severity,
        finding.rule,
        finding.path,
        finding.line_start,
        finding.col_start,
        finding.message,
    )


def _tool_name(sample: DiagnosticFixture) -> str:
    return sample.tool


@pytest.mark.parametrize("sample", DIAGNOSTIC_FIXTURES, ids=_tool_name)
def test_minimal_diagnostic_matches_the_finding_fields(sample: DiagnosticFixture) -> None:
    assert _FORMAT_MARK[sample.tool] in sample.origin
    assert sample.expected[0] == sample.tool
    found = FindingParser.parse(sample.document, project_root=sample.project_root)
    assert len(found) == 1
    finding = found[0]
    assert type(finding.category) is FindingCategory
    assert type(finding.severity) is FindingSeverity
    assert type(finding.line_start) is int
    assert type(finding.col_start) is int
    assert _identity(finding) == sample.expected


def test_empty_analyzer_result_has_no_findings() -> None:
    assert EMPTY_ANALYZER_DOCUMENT == "[]"
    assert "--output-format json" in EMPTY_ANALYZER_ORIGIN
    assert FindingParser.parse(EMPTY_ANALYZER_DOCUMENT) == ()


def test_broken_document_reports_malformed_diagnostic() -> None:
    assert "not valid JSON" in BROKEN_ANALYZER_ORIGIN
    with pytest.raises(AconsoleError) as caught:
        _ = FindingParser.parse(BROKEN_ANALYZER_DOCUMENT)
    error = caught.value
    assert error.code == ErrorCode.PARSE_ERROR
    assert error.category == ErrorCategory.VALIDATION
    assert error.details["kind"] == MALFORMED_KIND


def test_unknown_format_reports_a_different_diagnostic() -> None:
    assert "eslint" in UNKNOWN_ANALYZER_ORIGIN
    with pytest.raises(AconsoleError) as caught:
        _ = FindingParser.parse(UNKNOWN_ANALYZER_DOCUMENT)
    error = caught.value
    assert error.code == ErrorCode.INVALID_PARAMS
    assert error.category == ErrorCategory.VALIDATION
    assert error.details["kind"] == UNKNOWN_KIND
    assert error.code != ErrorCode.PARSE_ERROR
    assert UNKNOWN_KIND != MALFORMED_KIND
