"""Map a decoded diagnostic onto a tool category, rule, and source span."""

from __future__ import annotations

from collections.abc import Mapping

from core.tools.json_text_parser import JsonValue
from domain.quality.finding_enums import FindingCategory
from infrastructure.quality.diagnostic_decode import as_object, as_str, malformed

_CARGO_REASONS = frozenset(
    {
        "compiler-message",
        "compiler-artifact",
        "build-script-executed",
        "build-finished",
    }
)
_RUFF_KEYS = frozenset({"filename", "location", "end_location", "noqa_row"})
_DOTNET_KEYS = frozenset({"FileChanges", "FilePath", "DocumentId"})


def ruff_category(rule: str) -> FindingCategory:
    if rule in {"invalid-syntax", "syntax-error"}:
        return FindingCategory.SYNTAX
    if rule == "C901":
        return FindingCategory.COMPLEXITY
    if len(rule) > 1 and rule[0] == "S" and rule[1:].isdigit():
        return FindingCategory.SECURITY
    return FindingCategory.LINT


def cargo_category(rule: str) -> FindingCategory:
    if rule.startswith("E") and rule[1:].isdigit():
        return FindingCategory.TYPING
    if rule == "rustc":
        return FindingCategory.SYNTAX
    return FindingCategory.LINT


def cargo_rule(message: Mapping[str, JsonValue]) -> str:
    code = message.get("code")
    if code is None:
        return "rustc"
    return as_str(as_object(code, "Cargo diagnostic code").get("code"), "Cargo rule")


def dotnet_category(rule: str) -> FindingCategory:
    if rule.startswith("CS1"):
        return FindingCategory.SYNTAX
    if rule.startswith("CS"):
        return FindingCategory.TYPING
    return FindingCategory.LINT


def tsc_category(rule: str) -> FindingCategory:
    number = rule.removeprefix("TS")
    if number == rule or not number.isdigit():
        malformed("TypeScript rule is not a TS code")
    if 1000 <= int(number) <= 1999:
        return FindingCategory.SYNTAX
    return FindingCategory.TYPING


def primary_span(message: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    spans = message.get("spans")
    if not isinstance(spans, list) or not spans:
        malformed("Cargo diagnostic has no source span")
    chosen: dict[str, JsonValue] | None = None
    for span in spans:
        record = as_object(span, "Cargo span")
        if record.get("is_primary") is True:
            return record
        if chosen is None:
            chosen = record
    if chosen is None:
        malformed("Cargo diagnostic has no source span")
    return chosen


def array_shape(value: JsonValue) -> str:
    if not isinstance(value, dict):
        return "unknown"
    ruff = any(key in value for key in _RUFF_KEYS)
    dotnet = any(key in value for key in _DOTNET_KEYS)
    if ruff and dotnet:
        return "ambiguous"
    if ruff:
        return "ruff"
    if dotnet:
        return "dotnet"
    return "unknown"


def is_cargo_message(value: JsonValue) -> bool:
    if not isinstance(value, dict):
        return False
    reason = value.get("reason")
    return isinstance(reason, str) and reason in _CARGO_REASONS
