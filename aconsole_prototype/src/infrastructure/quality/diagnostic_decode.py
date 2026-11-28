"""Field readers shared by the analyzer converters.

A broken document and an unrecognized format use different error codes.
Paths are lexical and stay inside the analysis root.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.quality.finding_enums import FindingSeverity

MALFORMED_KIND = "malformed"
UNKNOWN_KIND = "unknown_format"

_ERROR = FindingSeverity.ERROR
_WARNING = FindingSeverity.WARNING
_INFO = FindingSeverity.INFO
SEVERITY: dict[str, Mapping[str, FindingSeverity]] = {
    "ruff": {"error": _ERROR, "warning": _WARNING, "info": _INFO},
    "cargo": {
        "error": _ERROR,
        "warning": _WARNING,
        "note": _INFO,
        "help": _INFO,
        "failure-note": _INFO,
        "error: internal compiler error": _ERROR,
    },
    "dotnet": {"error": _ERROR, "warning": _WARNING, "warn": _WARNING, "info": _INFO},
    "tsc": {"error": _ERROR, "warning": _WARNING, "suggestion": _INFO, "message": _INFO},
}


def severity(raw: str, tool: str) -> FindingSeverity:
    found = SEVERITY[tool].get(raw.strip().lower())
    if found is None:
        malformed(f"Unsupported {tool} severity '{raw}'")
    return found


def project_path(raw: str, project_root: str) -> str:
    if _controlled(raw) or _controlled(project_root):
        malformed("Diagnostic path is outside the project")
    root = project_root.replace("\\", "/").rstrip("/")
    path = raw.replace("\\", "/")
    if root and (path == root or path.startswith(f"{root}/")):
        path = path[len(root) :].lstrip("/")
    if path.startswith("./"):
        path = path[2:]
    outside = path == "" or path.startswith("/") or _has_drive(path)
    outside = outside or any(part in {"", ".", ".."} for part in path.split("/"))
    if outside:
        malformed("Diagnostic path is outside the project")
    return path


def positive_int(value: JsonValue | None, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        malformed(f"{label} is not a positive integer")
    return value


def positive_decimal(raw: str) -> int:
    if not raw.isdigit() or int(raw) < 1:
        malformed("tsc position is not a positive integer")
    return int(raw)


def as_object(value: JsonValue | None, label: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        malformed(f"{label} is not an object")
    return value


def as_str(value: JsonValue | None, label: str) -> str:
    if not isinstance(value, str) or value == "":
        malformed(f"{label} is missing")
    return value


def group(matched: re.Match[str], name: str) -> str:
    value = matched.group(name)
    if not isinstance(value, str):
        malformed("Malformed analyzer diagnostic")
    return value


def loads_line(line: str) -> JsonValue:
    try:
        return JsonSerializer.loads(line)
    except AconsoleError as error:
        if error.code != ErrorCode.INVALID_PARAMS:
            raise
        malformed("Malformed analyzer diagnostic")


def malformed(message: str) -> NoReturn:
    _fail(ErrorCode.PARSE_ERROR, MALFORMED_KIND, message)


def unknown(message: str) -> NoReturn:
    _fail(ErrorCode.INVALID_PARAMS, UNKNOWN_KIND, message)


def _fail(code: ErrorCode, kind: str, message: str) -> NoReturn:
    raise AconsoleError(
        code=code,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"kind": kind},
    )


def _controlled(value: str) -> bool:
    return any(ord(char) < 32 for char in value)


def _has_drive(path: str) -> bool:
    return len(path) >= 2 and path[0].isalpha() and path[1] == ":"
