"""Published analyzer documents for the finding parser and for I18.

Each sample is a minimal document in the form that tool actually emits,
the expected ActionableFinding fields, and the origin of that format.
I18 can replay these documents when it builds a profile report.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.quality.finding_enums import FindingCategory, FindingSeverity

type FindingIdentity = tuple[str, FindingCategory, FindingSeverity, str, str, int, int, str]

_ANALYSIS_ROOT = "/work"
_WINDOWS_ROOT = "C:/work"

_RUFF_ORIGIN = (
    "ruff check --output-format json, renderer "
    "astral-sh/ruff crates/ruff_db/src/diagnostic/render/json.rs. "
    "The document is an array of objects with code, severity, message, "
    "filename, and 1-based location.row/location.column. end_location is "
    "part of the published object and is not copied; ActionableFinding "
    "stores the start only. This filename is absolute under /work."
)

_CARGO_ORIGIN = (
    "cargo clippy --message-format=json. A diagnostic line has reason "
    "compiler-message and a rustc JSON diagnostic "
    "(https://doc.rust-lang.org/rustc/json.html). level is error, warning, "
    "note, help, or failure-note. The finding uses the primary span's "
    "file_name, line_start, and column_start, all 1-based. line_end and "
    "column_end are not copied."
)

_DOTNET_ORIGIN = (
    "dotnet format --report, the JSON array written by "
    "Microsoft.CodeAnalysis.Tools.ReportWriter. FileChanges carry "
    "LineNumber, CharNumber, DiagnosticId, and FormatDescription. "
    "Current SDKs prefix the description with the severity and the id. "
    "LineNumber and CharNumber are 1-based. This path keeps the Windows "
    "separators that the report writer emits."
)

_TSC_ORIGIN = (
    "tsc --pretty false, reportDiagnosticSimply in the TypeScript compiler. "
    "The published line is path(line,character): category TScode: message, "
    "with line and character already 1-based. TypeScript does not emit a "
    "JSON diagnostic; microsoft/TypeScript#63632 was not accepted for 7.0."
)

_RUFF_DOCUMENT = """\
[
  {
    "code": "F401",
    "severity": "error",
    "message": "`os` imported but unused",
    "filename": "/work/src/app.py",
    "location": {"row": 1, "column": 8},
    "end_location": {"row": 1, "column": 10}
  }
]
"""

_CARGO_DOCUMENT = """\
{
  "reason": "compiler-message",
  "message": {
    "$message_type": "diagnostic",
    "level": "warning",
    "message": "unused variable: `x`",
    "code": {"code": "unused_variables", "explanation": null},
    "spans": [
      {
        "file_name": "/work/src/lib.rs",
        "line_start": 2,
        "line_end": 2,
        "column_start": 9,
        "column_end": 10,
        "is_primary": true
      }
    ]
  }
}
"""

_DOTNET_DOCUMENT = r"""
[
  {
    "FilePath": "C:\\work\\src\\Calculator.cs",
    "FileChanges": [
      {
        "LineNumber": 7,
        "CharNumber": 13,
        "DiagnosticId": "IDE0007",
        "FormatDescription": "warning IDE0007: use 'var' instead of explicit type"
      }
    ]
  }
]
"""

_TSC_DOCUMENT = "src/main.ts(6,27): error TS2322: Type 'string' is not assignable to type 'number'."

_RUFF_EXPECTED: FindingIdentity = (
    "ruff",
    FindingCategory.LINT,
    FindingSeverity.ERROR,
    "F401",
    "src/app.py",
    1,
    8,
    "`os` imported but unused",
)

_CARGO_EXPECTED: FindingIdentity = (
    "cargo",
    FindingCategory.LINT,
    FindingSeverity.WARNING,
    "unused_variables",
    "src/lib.rs",
    2,
    9,
    "unused variable: `x`",
)

_DOTNET_EXPECTED: FindingIdentity = (
    "dotnet",
    FindingCategory.LINT,
    FindingSeverity.WARNING,
    "IDE0007",
    "src/Calculator.cs",
    7,
    13,
    "use 'var' instead of explicit type",
)

_TSC_EXPECTED: FindingIdentity = (
    "tsc",
    FindingCategory.TYPING,
    FindingSeverity.ERROR,
    "TS2322",
    "src/main.ts",
    6,
    27,
    "Type 'string' is not assignable to type 'number'.",
)


@dataclass(frozen=True, slots=True)
class DiagnosticFixture:
    """One minimal diagnostic document and the finding it must produce."""

    tool: str
    origin: str
    document: str
    project_root: str
    expected: FindingIdentity


DIAGNOSTIC_FIXTURES: tuple[DiagnosticFixture, ...] = (
    DiagnosticFixture("ruff", _RUFF_ORIGIN, _RUFF_DOCUMENT, _ANALYSIS_ROOT, _RUFF_EXPECTED),
    DiagnosticFixture("cargo", _CARGO_ORIGIN, _CARGO_DOCUMENT, _ANALYSIS_ROOT, _CARGO_EXPECTED),
    DiagnosticFixture("dotnet", _DOTNET_ORIGIN, _DOTNET_DOCUMENT, _WINDOWS_ROOT, _DOTNET_EXPECTED),
    DiagnosticFixture("tsc", _TSC_ORIGIN, _TSC_DOCUMENT, _ANALYSIS_ROOT, _TSC_EXPECTED),
)

EMPTY_ANALYZER_DOCUMENT = "[]"
EMPTY_ANALYZER_ORIGIN = (
    "ruff check --output-format json and dotnet format --report both emit "
    "[] when the analyzer finds nothing. An empty array has no findings."
)

BROKEN_ANALYZER_DOCUMENT = '{"code":"F401","filename":"src/app.py"'
BROKEN_ANALYZER_ORIGIN = (
    "Truncated JSON object. The document is not valid JSON, so it cannot "
    "be a ruff, cargo, dotnet, or tsc diagnostic."
)

UNKNOWN_ANALYZER_DOCUMENT = '{"schema":"eslint","results":[]}'
UNKNOWN_ANALYZER_ORIGIN = (
    "Valid JSON object whose schema is eslint, not ruff --output-format json, "
    "cargo --message-format=json, dotnet format --report, or tsc --pretty false."
)
