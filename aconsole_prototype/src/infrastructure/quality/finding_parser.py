"""Normalize ruff, cargo, dotnet, and tsc documents into ActionableFinding values.

Each converter reads the tool, rule, severity, project path, and start
position. End ranges stay in the source document. An empty report has no
findings. A broken document and an unknown format raise different diagnostics.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.quality.actionable_finding import ActionableFinding
from infrastructure.quality.diagnostic_classify import (
    array_shape,
    cargo_category,
    cargo_rule,
    dotnet_category,
    is_cargo_message,
    primary_span,
    ruff_category,
    tsc_category,
)
from infrastructure.quality.diagnostic_decode import (
    as_object,
    as_str,
    group,
    loads_line,
    malformed,
    positive_decimal,
    positive_int,
    project_path,
    severity,
    unknown,
)

_TSC_LINE = re.compile(
    r"^(?P<path>.+)\((?P<line>[0-9]+),(?P<column>[0-9]+)\): "
    + r"(?P<severity>error|warning|suggestion|message) "
    + r"(?P<rule>TS[0-9]+): (?P<message>.*)$"
)
_DOTNET_TEXT = re.compile(
    r"^(?P<severity>error|warning|warn|info)\s+"
    + r"(?P<rule>[A-Za-z][A-Za-z0-9]*):\s*(?P<message>.*)$",
    re.IGNORECASE,
)


class FindingParser:
    """Convert one analyzer document into actionable findings."""

    @staticmethod
    def parse(document: str, *, project_root: str = "") -> tuple[ActionableFinding, ...]:
        """Decode ``document`` into findings whose paths stay inside ``project_root``."""
        text = document.strip()
        if text == "":
            return ()
        try:
            value = JsonSerializer.loads(text)
        except AconsoleError as error:
            if error.code != ErrorCode.INVALID_PARAMS:
                raise
            return _parse_text(text, project_root)
        return _parse_json(value, project_root)


def _parse_json(value: JsonValue, project_root: str) -> tuple[ActionableFinding, ...]:
    if isinstance(value, list):
        return _from_array(value, project_root)
    if is_cargo_message(value):
        return _from_cargo((value,), project_root)
    unknown("Unknown analyzer diagnostic format")


def _parse_text(text: str, project_root: str) -> tuple[ActionableFinding, ...]:
    lines = tuple(line.strip() for line in text.splitlines() if line.strip())
    if lines and all(_TSC_LINE.fullmatch(line) for line in lines):
        return tuple(_tsc_finding(line, project_root) for line in lines)
    decoded = tuple(loads_line(line) for line in lines)
    if decoded and all(is_cargo_message(item) for item in decoded):
        return _from_cargo(decoded, project_root)
    if decoded and all(isinstance(item, dict) for item in decoded):
        unknown("Unknown analyzer diagnostic format")
    malformed("Malformed analyzer diagnostic")


def _from_array(items: Sequence[JsonValue], project_root: str) -> tuple[ActionableFinding, ...]:
    if not items:
        return ()
    shapes = tuple(array_shape(item) for item in items)
    if "ambiguous" in shapes or any(shape != shapes[0] for shape in shapes):
        malformed("Malformed analyzer diagnostic")
    if shapes[0] == "ruff":
        return tuple(_ruff_finding(item, project_root) for item in items)
    if shapes[0] == "dotnet":
        return _from_dotnet(items, project_root)
    unknown("Unknown analyzer diagnostic format")


def _ruff_finding(value: JsonValue, project_root: str) -> ActionableFinding:
    record = as_object(value, "Ruff diagnostic")
    rule = as_str(record.get("code"), "Ruff rule")
    location = as_object(record.get("location"), "Ruff location")
    return ActionableFinding(
        tool="ruff",
        category=ruff_category(rule),
        severity=severity(as_str(record.get("severity"), "Ruff severity"), "ruff"),
        rule=rule,
        path=project_path(as_str(record.get("filename"), "Ruff path"), project_root),
        line_start=positive_int(location.get("row"), "Ruff line"),
        col_start=positive_int(location.get("column"), "Ruff column"),
        message=as_str(record.get("message"), "Ruff message"),
    )


def _from_cargo(items: Sequence[JsonValue], project_root: str) -> tuple[ActionableFinding, ...]:
    findings: list[ActionableFinding] = []
    for item in items:
        record = as_object(item, "Cargo message")
        if record.get("reason") != "compiler-message":
            continue
        message = as_object(record.get("message"), "Cargo diagnostic")
        span = primary_span(message)
        rule = cargo_rule(message)
        findings.append(
            ActionableFinding(
                tool="cargo",
                category=cargo_category(rule),
                severity=severity(as_str(message.get("level"), "Cargo severity"), "cargo"),
                rule=rule,
                path=project_path(as_str(span.get("file_name"), "Cargo path"), project_root),
                line_start=positive_int(span.get("line_start"), "Cargo line"),
                col_start=positive_int(span.get("column_start"), "Cargo column"),
                message=as_str(message.get("message"), "Cargo message"),
            )
        )
    return tuple(findings)


def _from_dotnet(items: Sequence[JsonValue], project_root: str) -> tuple[ActionableFinding, ...]:
    findings: list[ActionableFinding] = []
    for item in items:
        record = as_object(item, "dotnet report entry")
        path = project_path(as_str(record.get("FilePath"), "dotnet path"), project_root)
        changes = record.get("FileChanges")
        if not isinstance(changes, list):
            malformed("dotnet FileChanges is not an array")
        findings.extend(_dotnet_finding(change, path) for change in changes)
    return tuple(findings)


def _dotnet_finding(value: JsonValue, path: str) -> ActionableFinding:
    change = as_object(value, "dotnet file change")
    rule = as_str(change.get("DiagnosticId"), "dotnet rule")
    matched = _DOTNET_TEXT.fullmatch(as_str(change.get("FormatDescription"), "dotnet description"))
    if matched is None or group(matched, "rule") != rule or group(matched, "message") == "":
        malformed("dotnet FormatDescription does not identify the diagnostic")
    return ActionableFinding(
        tool="dotnet",
        category=dotnet_category(rule),
        severity=severity(group(matched, "severity"), "dotnet"),
        rule=rule,
        path=path,
        line_start=positive_int(change.get("LineNumber"), "dotnet line"),
        col_start=positive_int(change.get("CharNumber"), "dotnet column"),
        message=group(matched, "message"),
    )


def _tsc_finding(line: str, project_root: str) -> ActionableFinding:
    matched = _TSC_LINE.fullmatch(line)
    if matched is None or group(matched, "message") == "":
        malformed("Malformed tsc diagnostic")
    rule = group(matched, "rule")
    return ActionableFinding(
        tool="tsc",
        category=tsc_category(rule),
        severity=severity(group(matched, "severity"), "tsc"),
        rule=rule,
        path=project_path(group(matched, "path"), project_root),
        line_start=positive_decimal(group(matched, "line")),
        col_start=positive_decimal(group(matched, "column")),
        message=group(matched, "message"),
    )
